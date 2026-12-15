"""SQLite 数据层：建表、种子数据、常用查询。

时间统一用本地时间字符串 'YYYY-MM-DD HH:MM'（项目假设运行在北京时间）。
"""

import json
import sqlite3
from datetime import datetime, timedelta

from config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS user (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    city        TEXT,
    profile     TEXT DEFAULT '{}',      -- JSON：怕冷/易过敏/作息偏好
    push_channel TEXT DEFAULT 'web',
    quiet_start TEXT,
    quiet_end   TEXT,
    created_at  TEXT DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS schedule (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL,
    title          TEXT NOT NULL,
    type           TEXT DEFAULT 'task',   -- course/exam/ddl/activity/task
    start_at       TEXT NOT NULL,
    end_at         TEXT,
    location       TEXT,
    note           TEXT,
    remind_minutes INTEGER DEFAULT 60,
    status         TEXT DEFAULT 'active', -- active/done/cancelled
    created_at     TEXT DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_schedule_time ON schedule(user_id, start_at);

CREATE TABLE IF NOT EXISTS reminder (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    schedule_id INTEGER,
    kind        TEXT,                     -- weather/schedule/daily
    fire_at     TEXT NOT NULL,
    content     TEXT NOT NULL,
    channel     TEXT DEFAULT 'web',
    status      TEXT DEFAULT 'pending',   -- pending/sent/skipped/failed
    sent_at     TEXT,
    created_at  TEXT DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS weather_cache (
    city       TEXT NOT NULL,
    date       TEXT NOT NULL,
    payload    TEXT NOT NULL,
    source     TEXT,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (city, date)
);

CREATE TABLE IF NOT EXISTS health_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    date       TEXT NOT NULL,
    kind       TEXT NOT NULL,             -- sleep/sport/diet/mood
    value      REAL,
    note       TEXT,
    created_at TEXT DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS conversation (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    session_id TEXT,
    role       TEXT NOT NULL,             -- user/assistant/tool
    content    TEXT,
    intent     TEXT,
    tool_calls TEXT,
    created_at TEXT DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS usage_log (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    model             TEXT,
    prompt_tokens     INTEGER DEFAULT 0,
    completion_tokens INTEGER DEFAULT 0,
    latency_ms        INTEGER DEFAULT 0,
    created_at        TEXT DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS feedback (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER,
    user_id    INTEGER,
    kind       TEXT,                      -- up/down/correct
    note       TEXT,
    created_at TEXT DEFAULT (datetime('now','localtime'))
);
"""


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(settings.DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(seed: bool = True) -> None:
    with connect() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
    if seed:
        seed_db()


def query(sql: str, args: tuple = ()) -> list[sqlite3.Row]:
    with connect() as conn:
        return conn.execute(sql, args).fetchall()


def execute(sql: str, args: tuple = ()) -> int:
    with connect() as conn:
        cur = conn.execute(sql, args)
        return cur.lastrowid


def seed_db() -> None:
    """首次运行灌入演示用户与示例日程（日期相对今天生成，保证演示永远有内容）。"""
    if query("SELECT id FROM user WHERE id=?", (settings.DEFAULT_USER_ID,)):
        return
    execute(
        "INSERT INTO user(id,name,city,profile,quiet_start,quiet_end) VALUES(?,?,?,?,?,?)",
        (
            settings.DEFAULT_USER_ID,
            "同学",
            settings.CITY_NAME,
            json.dumps({"怕冷": True, "住宿": True, "年级": "大二"}, ensure_ascii=False),
            "23:30",
            "07:00",
        ),
    )
    seed_samples()


def reset_demo() -> None:
    """清空日程与提醒并重新灌入示例数据（评测前保证状态干净）。"""
    execute("DELETE FROM schedule")
    execute("DELETE FROM reminder")
    execute("DELETE FROM sqlite_sequence WHERE name IN ('schedule','reminder')")
    seed_samples()


def seed_samples() -> None:
    """只插示例日程，不动 user 表。"""
    base = datetime.now().replace(second=0, microsecond=0)
    samples = [
        ("高等数学（早八）", "course", base.replace(hour=8, minute=0) + timedelta(days=1),
         base.replace(hour=9, minute=40) + timedelta(days=1), "A3-201", 30),
        ("人工智能导论 第三章复习", "task", base.replace(hour=19, minute=0),
         base.replace(hour=21, minute=0), "图书馆 4 楼", 60),
        ("《程序设计》大作业 DDL", "ddl", base.replace(hour=23, minute=59) + timedelta(days=4),
         None, "线上提交", 1440),
        ("体质测试（800 米）", "exam", base.replace(hour=15, minute=0) + timedelta(days=6),
         base.replace(hour=17, minute=0) + timedelta(days=6), "东区田径场", 120),
    ]
    for title, typ, start, end, loc, remind in samples:
        execute(
            "INSERT INTO schedule(user_id,title,type,start_at,end_at,location,remind_minutes)"
            " VALUES(?,?,?,?,?,?,?)",
            (
                settings.DEFAULT_USER_ID,
                title,
                typ,
                start.strftime("%Y-%m-%d %H:%M"),
                end.strftime("%Y-%m-%d %H:%M") if end else None,
                loc,
                remind,
            ),
        )


# ---------------- 日程 ----------------

def list_schedules(user_id: int, start: str, end: str) -> list[dict]:
    rows = query(
        "SELECT * FROM schedule WHERE user_id=? AND status='active'"
        " AND start_at >= ? AND start_at < ? ORDER BY start_at LIMIT 50",
        (user_id, start, end),
    )
    return [dict(r) for r in rows]


def add_schedule(user_id: int, title: str, start_at: str, end_at: str | None = None,
                 location: str | None = None, type_: str = "task",
                 remind_minutes: int = 60, note: str | None = None) -> int:
    return execute(
        "INSERT INTO schedule(user_id,title,type,start_at,end_at,location,remind_minutes,note)"
        " VALUES(?,?,?,?,?,?,?,?)",
        (user_id, title, type_, start_at, end_at, location, remind_minutes, note),
    )


def update_schedule(schedule_id: int, user_id: int, fields: dict) -> bool:
    allowed = {"title", "type", "start_at", "end_at", "location", "remind_minutes", "note", "status"}
    fields = {k: v for k, v in fields.items() if k in allowed}
    if not fields:
        return False
    cols = ", ".join(f"{k}=?" for k in fields)
    args = tuple(fields.values()) + (schedule_id, user_id)
    with connect() as conn:
        cur = conn.execute(f"UPDATE schedule SET {cols} WHERE id=? AND user_id=?", args)
        return cur.rowcount > 0


def get_user(user_id: int) -> dict | None:
    rows = query("SELECT * FROM user WHERE id=?", (user_id,))
    return dict(rows[0]) if rows else None


# ---------------- 天气缓存 ----------------

def cache_weather(city: str, date: str, payload: dict, source: str) -> None:
    execute(
        "INSERT INTO weather_cache(city,date,payload,source,fetched_at) VALUES(?,?,?,?,?)"
        " ON CONFLICT(city,date) DO UPDATE SET payload=excluded.payload,"
        " source=excluded.source, fetched_at=excluded.fetched_at",
        (city, date, json.dumps(payload, ensure_ascii=False), source, now_str()),
    )


def cached_weather(city: str, date: str) -> dict | None:
    rows = query("SELECT * FROM weather_cache WHERE city=? AND date=?", (city, date))
    if not rows:
        return None
    row = dict(rows[0])
    try:
        row["payload"] = json.loads(row["payload"])
    except json.JSONDecodeError:
        return None
    return row


# ---------------- 对话与用量 ----------------

def log_message(user_id: int, session_id: str, role: str, content: str,
                intent: str | None = None, tool_calls: list | None = None) -> None:
    execute(
        "INSERT INTO conversation(user_id,session_id,role,content,intent,tool_calls)"
        " VALUES(?,?,?,?,?,?)",
        (
            user_id,
            session_id,
            role,
            content,
            intent,
            json.dumps(tool_calls, ensure_ascii=False) if tool_calls else None,
        ),
    )


def recent_messages(user_id: int, session_id: str, limit: int = 8) -> list[dict]:
    rows = query(
        "SELECT role, content FROM conversation WHERE user_id=? AND session_id=?"
        " AND role IN ('user','assistant') ORDER BY id DESC LIMIT ?",
        (user_id, session_id, limit),
    )
    return [dict(r) for r in reversed(rows)]


def log_usage(model: str, prompt_tokens: int, completion_tokens: int, latency_ms: int) -> None:
    execute(
        "INSERT INTO usage_log(model,prompt_tokens,completion_tokens,latency_ms)"
        " VALUES(?,?,?,?)",
        (model, prompt_tokens, completion_tokens, latency_ms),
    )


# ---------------- 提醒 ----------------

def add_reminder(user_id: int, kind: str, fire_at: str, content: str,
                 schedule_id: int | None = None, channel: str = "web") -> int:
    return execute(
        "INSERT INTO reminder(user_id,schedule_id,kind,fire_at,content,channel)"
        " VALUES(?,?,?,?,?,?)",
        (user_id, schedule_id, kind, fire_at, content, channel),
    )


def has_reminder(schedule_id: int, kind: str) -> bool:
    return bool(query(
        "SELECT 1 FROM reminder WHERE schedule_id=? AND kind=? LIMIT 1",
        (schedule_id, kind),
    ))


def has_daily_brief_on(date_str: str) -> bool:
    return bool(query(
        "SELECT 1 FROM reminder WHERE kind='daily' AND substr(fire_at,1,10)=? LIMIT 1",
        (date_str,),
    ))


def pending_reminders(limit: int = 20) -> list[dict]:
    rows = query(
        "SELECT * FROM reminder WHERE status='pending' ORDER BY fire_at LIMIT ?",
        (limit,),
    )
    return [dict(r) for r in rows]


def mark_reminder(rid: int, status: str = "sent") -> None:
    execute(
        "UPDATE reminder SET status=?, sent_at=datetime('now','localtime') WHERE id=?",
        (status, rid),
    )


def recent_reminders(hours: int = 24, limit: int = 10) -> list[dict]:
    rows = query(
        "SELECT * FROM reminder WHERE status='sent'"
        " AND sent_at >= datetime('now','localtime',?)"
        " ORDER BY id DESC LIMIT ?",
        (f"-{hours} hours", limit),
    )
    return [dict(r) for r in rows]
