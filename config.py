"""全局配置。

设计说明：
- 所有密钥走环境变量 / .env，代码与报告里不出现明文（报告"过程论述"可直接引用这条）。
- 零第三方依赖，直接读文件，不需要 python-dotenv。
"""

import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
ROOT_DIR = APP_DIR.parent
DATA_DIR = APP_DIR / "data"
WEB_DIR = APP_DIR / "web"
KNOWLEDGE_DIR = APP_DIR / "knowledge"


def _load_env_files() -> None:
    """按优先级加载 .env：应用目录 > 上级 setup/。已存在的环境变量不覆盖。"""
    for path in (APP_DIR / ".env", ROOT_DIR / "setup" / ".env"):
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key, val = key.strip(), val.strip().strip('"').strip("'")
            if key and val and not os.environ.get(key):
                os.environ[key] = val


_load_env_files()


def _num(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return float(default)


class Settings:
    # ---- 大模型 ----
    API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
    BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
    MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")
    LLM_TIMEOUT = int(_num("LLM_TIMEOUT", 60))

    # ---- 天气 ----
    QWEATHER_KEY = os.getenv("QWEATHER_KEY", "")
    QWEATHER_HOST = os.getenv("QWEATHER_HOST", "")
    AMAP_KEY = os.getenv("AMAP_KEY", "")
    CITY_NAME = os.getenv("DEFAULT_CITY_NAME", "广州")
    CITY_ID = os.getenv("DEFAULT_CITY_ID", "101280101")
    LAT = _num("DEFAULT_LAT", 23.13)
    LON = _num("DEFAULT_LON", 113.26)
    WEATHER_TTL = int(_num("WEATHER_TTL", 1800))  # 缓存秒数

    # ---- 服务 ----
    HOST = os.getenv("HOST", "127.0.0.1")
    PORT = int(_num("PORT", 8765))
    DB_PATH = DATA_DIR / "app.db"
    DEFAULT_USER_ID = 1

    # ---- 提醒 ----
    DAILY_BRIEF_AT = os.getenv("DAILY_BRIEF_AT", "21:00")  # 每日推演时间
    TZ = os.getenv("TZ", "Asia/Shanghai")


settings = Settings()
DATA_DIR.mkdir(parents=True, exist_ok=True)


def assert_ready() -> None:
    if not settings.API_KEY:
        raise SystemExit(
            "缺少 DEEPSEEK_API_KEY。\n"
            "请把 Key 填进 course-design/setup/.env 后重试。"
        )
