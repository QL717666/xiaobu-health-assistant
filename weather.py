"""天气数据层：Open-Meteo（免 Key）+ 和风天气（可选）双源，带缓存与降级。

设计要点（报告可写）：
- 双源可切换：配置了和风 Key 就优先和风（含灾害预警），否则用 Open-Meteo。
- 失败降级：接口异常时读 SQLite 缓存并把 source 标记为 cache，前端提示"数据可能不是最新"。
- 缓存：同一城市同一天 30 分钟内不重复请求，保护免费额度。
"""

import gzip
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

import db
from config import settings

# WMO 天气代码 → 中文
WMO = {
    0: "晴", 1: "晴间多云", 2: "多云", 3: "阴",
    45: "雾", 48: "雾凇",
    51: "小毛毛雨", 53: "毛毛雨", 55: "大毛毛雨",
    56: "冻毛毛雨", 57: "强冻毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨",
    66: "冻雨", 67: "强冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "米雪",
    80: "阵雨", 81: "强阵雨", 82: "暴雨",
    85: "阵雪", 86: "强阵雪",
    95: "雷阵雨", 96: "雷阵雨伴冰雹", 99: "强雷阵雨伴冰雹",
}

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


class WeatherError(RuntimeError):
    pass


def _http_json(url: str, headers: dict | None = None, timeout: int = 12) -> dict:
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    # 和风会强制 gzip 返回（即使请求头没声明），这里统一解一次
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return json.loads(raw.decode("utf-8", "ignore"))


def _fetch_open_meteo(days: int) -> tuple[list[dict], str]:
    params = {
        "latitude": settings.LAT,
        "longitude": settings.LON,
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                 "precipitation_probability_max,precipitation_sum,"
                 "wind_speed_10m_max,apparent_temperature_min",
        "timezone": "Asia/Shanghai",
        "forecast_days": days,
        # 关键：Open-Meteo 默认风速单位是 km/h，不声明就会把 19km/h 当成 19m/s
        "wind_speed_unit": "ms",
    }
    url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(params)
    data = _http_json(url)
    daily = data.get("daily") or {}
    dates = daily.get("time") or []
    out = []
    for i, date in enumerate(dates):
        code = (daily.get("weather_code") or [None] * len(dates))[i]
        out.append({
            "date": date,
            "weekday": WEEKDAYS[datetime.strptime(date, "%Y-%m-%d").weekday()],
            "text": WMO.get(code, "未知"),
            "tmax": _pick(daily, "temperature_2m_max", i),
            "tmin": _pick(daily, "temperature_2m_min", i),
            "feels_min": _pick(daily, "apparent_temperature_min", i),
            "pop": _pick(daily, "precipitation_probability_max", i),
            "precip": _pick(daily, "precipitation_sum", i),
            "wind": _pick(daily, "wind_speed_10m_max", i),
        })
    return out, "open-meteo"


def _fetch_qweather(days: int) -> tuple[list[dict], str]:
    host = settings.QWEATHER_HOST or "devapi.qweather.com"
    url = f"https://{host}/v7/weather/{'7d' if days > 3 else '3d'}?location={settings.CITY_ID}"
    data = _http_json(url, headers={"X-QW-Api-Key": settings.QWEATHER_KEY})
    if str(data.get("code")) != "200":
        raise WeatherError(f"和风返回 code={data.get('code')}")
    out = []
    for item in (data.get("daily") or [])[:days]:
        date = item["fxDate"]
        wind_kmh = _to_float(item.get("windSpeedDay"))
        out.append({
            "date": date,
            "weekday": WEEKDAYS[datetime.strptime(date, "%Y-%m-%d").weekday()],
            "text": item.get("textDay", ""),
            "tmax": _to_float(item.get("tempMax")),
            "tmin": _to_float(item.get("tempMin")),
            "feels_min": None,
            # 和风日预报没有降水概率字段，保持 None，由 rain_probability() 用文本兜底
            "pop": None,
            "precip": _to_float(item.get("precip")),
            "wind": round(wind_kmh / 3.6, 1) if wind_kmh is not None else None,
            "wind_scale": item.get("windScaleDay"),
        })
    return out, "qweather"


def _pick(daily: dict, key: str, i: int):
    arr = daily.get(key) or []
    return arr[i] if i < len(arr) else None


def _to_float(val):
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def forecast(days: int = 7) -> dict:
    """返回 {'days': [...], 'source': str, 'stale': bool}。"""
    days = max(1, min(days, 7))
    cache_key = f"{settings.CITY_NAME}:{days}"
    cached = db.cached_weather(cache_key, "forecast")
    if cached and _fresh(cached["fetched_at"], settings.WEATHER_TTL):
        payload = dict(cached["payload"])
        payload["stale"] = False
        return payload

    errors = []
    for fetcher in (_fetch_qweather, _fetch_open_meteo):
        if fetcher is _fetch_qweather and not (settings.QWEATHER_KEY and settings.QWEATHER_HOST):
            continue
        try:
            items, source = fetcher(days)
            if not items:
                raise WeatherError("返回为空")
            # 统一"降水概率"口径，下游（工具/前端/规则引擎）只认 pop 字段
            for it in items:
                it["pop"] = rain_probability(it)
            payload = {"days": items, "source": source, "stale": False}
            db.cache_weather(cache_key, "forecast", payload, source)
            return payload
        except (WeatherError, urllib.error.URLError, TimeoutError, json.JSONDecodeError,
                KeyError, ValueError) as e:
            errors.append(f"{fetcher.__name__}: {e}")

    # 全部源都挂了 → 用过期缓存兜底
    if cached:
        payload = dict(cached["payload"])
        payload["stale"] = True
        payload["error"] = "；".join(errors)[:200]
        return payload
    raise WeatherError("天气服务暂时不可用，请稍后再试")


def _fresh(fetched_at: str, ttl: int) -> bool:
    try:
        dt = datetime.strptime(fetched_at, "%Y-%m-%d %H:%M")
    except ValueError:
        return False
    return (datetime.now() - dt).total_seconds() < ttl


def summary_line(item: dict) -> str:
    parts = [f"{item['weekday']} {item['date']} {item['text']}"]
    if item.get("tmin") is not None and item.get("tmax") is not None:
        parts.append(f"{item['tmin']:.0f}~{item['tmax']:.0f}℃")
    rain = rain_probability(item)
    if rain is not None:
        parts.append(f"降水概率 {rain:.0f}%")
    if item.get("wind") is not None:
        parts.append(f"最大风速 {item['wind']:.1f}m/s")
    return "，".join(parts)


def rain_probability(day: dict) -> float | None:
    """统一各数据源的"下雨可能性"。

    Open-Meteo 直接给降水概率；和风日预报没有该字段，用天气现象文本兜底
    （含"雨/雪"记为 70%，晴阴记 0%）。这个近似要在报告的局限性里写清楚。
    """
    pop = day.get("pop")
    if pop is not None:
        try:
            return float(pop)
        except (TypeError, ValueError):
            return None
    text = day.get("text") or ""
    if any(k in text for k in ("雨", "雪")):
        return 70.0
    return 0.0 if text else None


# ---------------- 突变检测（主动提醒的判定核心） ----------------

THRESHOLDS = {
    "drop_temp": 5.0,     # 次日最低温比今天低多少度算"降温"
    "cold_temp": 5.0,     # 最低温低于多少度要提醒保暖
    "hot_temp": 33.0,     # 最高温高于多少度要提醒防暑
    "rain_pop": 60.0,     # 降水概率阈值
    "wind_speed": 10.8,   # 6 级风 ≈ 10.8 m/s
}


def detect_alerts(days: list[dict]) -> list[dict]:
    """对比今天与明天，生成天气类提醒（规则引擎，不依赖大模型）。"""
    if len(days) < 2:
        return []
    today, tmr = days[0], days[1]
    alerts = []

    # 今天正在下的雨也要报，否则用户当下就淋雨了
    rain_today = rain_probability(today)
    if rain_today is not None and rain_today >= THRESHOLDS["rain_pop"]:
        alerts.append({
            "kind": "rain_today",
            "level": "medium",
            "text": f"今天{today.get('text') or '有降水'}，降水概率 {rain_today:.0f}%",
            "advice": "出门带伞",
        })

    if today.get("tmin") is not None and tmr.get("tmin") is not None:
        drop = today["tmin"] - tmr["tmin"]
        if drop >= THRESHOLDS["drop_temp"]:
            alerts.append({
                "kind": "temp_drop",
                "level": "high" if drop >= 8 else "medium",
                "text": f"明天气温下降 {drop:.0f}℃，最低 {tmr['tmin']:.0f}℃",
                "advice": "记得加外套，早晚温差大",
            })
    if tmr.get("tmin") is not None and tmr["tmin"] <= THRESHOLDS["cold_temp"]:
        alerts.append({
            "kind": "cold",
            "level": "medium",
            "text": f"明天最低温只有 {tmr['tmin']:.0f}℃",
            "advice": "穿厚一点，别只穿卫衣",
        })
    if tmr.get("tmax") is not None and tmr["tmax"] >= THRESHOLDS["hot_temp"]:
        alerts.append({
            "kind": "hot",
            "level": "medium",
            "text": f"明天最高温 {tmr['tmax']:.0f}℃",
            "advice": "带水杯，避开正午户外活动",
        })
    rain = rain_probability(tmr)
    if rain is not None and rain >= THRESHOLDS["rain_pop"]:
        alerts.append({
            "kind": "rain",
            "level": "medium",
            "text": f"明天降水概率 {rain:.0f}%（{tmr.get('text') or '有降水'}）",
            "advice": "带伞，鞋子选防水的",
        })
    if tmr.get("wind") is not None and tmr["wind"] >= THRESHOLDS["wind_speed"]:
        alerts.append({
            "kind": "wind",
            "level": "low",
            "text": f"明天最大风速 {tmr['wind']:.0f}m/s（约 {wind_level(tmr['wind'])} 级）",
            "advice": "骑车注意侧风，少走树下",
        })
    return alerts


def wind_level(ms: float) -> int:
    """风速 → 蒲福风级（近似）。"""
    thresholds = [0.3, 1.6, 3.4, 5.5, 8.0, 10.8, 13.9, 17.2, 20.8, 24.5, 28.5, 32.7]
    for level, upper in enumerate(thresholds):
        if ms < upper:
            return level
    return 12


def history(start_date: str, end_date: str) -> list[dict]:
    """历史日数据（Open-Meteo Archive），用于回放评测。"""
    params = {
        "latitude": settings.LAT,
        "longitude": settings.LON,
        "start_date": start_date,
        "end_date": end_date,
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                 "precipitation_sum,wind_speed_10m_max",
        "timezone": "Asia/Shanghai",
    }
    url = "https://archive-api.open-meteo.com/v1/archive?" + urllib.parse.urlencode(params)
    data = _http_json(url, timeout=30)
    daily = data.get("daily") or {}
    out = []
    for i, date in enumerate(daily.get("time") or []):
        out.append({
            "date": date,
            "weekday": WEEKDAYS[datetime.strptime(date, "%Y-%m-%d").weekday()],
            "tmax": _pick(daily, "temperature_2m_max", i),
            "tmin": _pick(daily, "temperature_2m_min", i),
            "precip": _pick(daily, "precipitation_sum", i),
            "wind": _pick(daily, "wind_speed_10m_max", i),
        })
    return out
