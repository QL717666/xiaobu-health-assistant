"""主动提醒引擎：规则判定 + 去重 + 定时巡检。

两条链路，都是纯规则算出来的，可复现、可测：
1. 日程提醒：事件开始前 N 分钟触发（N 由 schedule.remind_minutes 决定）。
2. 每日简报：每天 DAILY_BRIEF_AT（默认 21:00）把"明日天气突变 + 明日日程"合成一条。

去重靠 reminder 表：同一日程同一类型只生成一条，重复 tick 不会刷屏。
"""

import time
import traceback
from datetime import datetime, timedelta

import db
import weather
from config import settings


def _fmt_hm(dt: datetime) -> str:
    return dt.strftime("%H:%M")


def scan_schedule(now: datetime) -> list[dict]:
    """扫描未来 7 天的日程，把到点的生成提醒。"""
    created = []
    end = now + timedelta(days=7)
    rows = db.query(
        "SELECT * FROM schedule WHERE user_id=? AND status='active'"
        " AND start_at >= ? AND start_at <= ? ORDER BY start_at",
        (settings.DEFAULT_USER_ID, now.strftime("%Y-%m-%d %H:%M"),
         end.strftime("%Y-%m-%d %H:%M")),
    )
    for r in rows:
        try:
            start = datetime.strptime(r["start_at"], "%Y-%m-%d %H:%M")
        except ValueError:
            continue
        remind = int(r["remind_minutes"] or 60)
        fire = start - timedelta(minutes=remind)
        if fire > now:
            continue
        if db.has_reminder(r["id"], "schedule"):
            continue
        mins_left = int((start - now).total_seconds() // 60)
        if mins_left <= 0:
            when = "现在开始"
        elif mins_left < 60:
            when = f"{mins_left} 分钟后（{_fmt_hm(start)}）"
        else:
            when = f"{_fmt_hm(start)} 开始"
        place = f"，地点 {r['location']}" if r["location"] else ""
        content = f"{r['title']} {when}{place}"
        rid = db.add_reminder(
            settings.DEFAULT_USER_ID, "schedule",
            now.strftime("%Y-%m-%d %H:%M"), content, schedule_id=r["id"],
        )
        created.append({"id": rid, "kind": "schedule", "content": content})
    return created


def build_daily_brief(now: datetime) -> str | None:
    """明日简报：天气突变 + 明日日程，合成一段人话。"""
    try:
        data = weather.forecast(3)
    except Exception:
        return None
    days = data.get("days") or []
    if not days:
        return None
    tmr = days[1] if len(days) > 1 else days[0]
    alerts = weather.detect_alerts(days)

    parts = [
        f"明天{tmr['weekday']} {tmr['date'][5:]} {tmr.get('text', '')}，"
        f"{tmr.get('tmin', 0):.0f}~{tmr.get('tmax', 0):.0f}℃"
    ]
    if alerts:
        parts.append("；".join(a["text"] for a in alerts[:2]))

    tomorrow = (now + timedelta(days=1)).strftime("%Y-%m-%d")
    rows = db.query(
        "SELECT title,start_at,location FROM schedule WHERE user_id=? AND status='active'"
        " AND substr(start_at,1,10)=? ORDER BY start_at",
        (settings.DEFAULT_USER_ID, tomorrow),
    )
    if rows:
        items = "；".join(
            f"{r['start_at'][11:]} {r['title']}"
            + (f"（{r['location']}）" if r["location"] else "")
            for r in rows[:4]
        )
        parts.append(f"明天有 {len(rows)} 件事：{items}")
    else:
        parts.append("明天没有安排，适合早点睡")
    return "。".join(parts) + "。"


def daily_brief(now: datetime) -> list[dict]:
    """到了简报时间就生成一条，同一天只生成一次。"""
    hhmm = now.strftime("%H:%M")
    if hhmm < settings.DAILY_BRIEF_AT:
        return []
    today = now.strftime("%Y-%m-%d")
    if db.has_daily_brief_on(today):
        return []
    content = build_daily_brief(now)
    if not content:
        return []
    rid = db.add_reminder(settings.DEFAULT_USER_ID, "daily",
                          now.strftime("%Y-%m-%d %H:%M"), content)
    return [{"id": rid, "kind": "daily", "content": content}]


def dispatch(created: list[dict]) -> int:
    """把生成的提醒标记为已发送。当前渠道是站内（前端轮询展示）。

    换成邮件/企业微信只需在这里加分支，接口不变。
    """
    for item in created:
        db.mark_reminder(item["id"], "sent")
    return len(created)


def tick(now: datetime | None = None) -> list[dict]:
    now = now or datetime.now()
    created = scan_schedule(now) + daily_brief(now)
    if created:
        dispatch(created)
    return created


def run_forever(interval: int = 60) -> None:
    """后台巡检线程。"""
    while True:
        try:
            tick()
        except Exception:
            traceback.print_exc()
        time.sleep(interval)
