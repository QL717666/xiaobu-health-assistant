"""工具集：给大模型用的「手脚」。

每个工具：JSON Schema 声明 + 一个纯函数实现。实现里做参数容错与时间归一，
避免模型给错格式直接 500。
"""

import json
from datetime import datetime, timedelta

import db
import rag
import weather

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "查询未来几天的天气，并返回降温/降雨等突变提醒。用户问天气、要不要带伞、穿什么时必须调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "days": {"type": "integer", "description": "查询天数 1-7，默认 3"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_schedule",
            "description": "查询用户未来一段时间内的日程、课程、考试和 DDL。",
            "parameters": {
                "type": "object",
                "properties": {
                    "days": {"type": "integer", "description": "往后查几天，默认 7"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_schedule",
            "description": "新增一条日程。start_at 必须是 'YYYY-MM-DD HH:MM' 格式的绝对时间。",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "事件名，简短，如「交实验报告」"},
                    "start_at": {"type": "string", "description": "开始时间 YYYY-MM-DD HH:MM"},
                    "end_at": {"type": "string", "description": "结束时间，可空"},
                    "location": {"type": "string", "description": "地点，可空"},
                    "type": {
                        "type": "string",
                        "enum": ["course", "exam", "ddl", "activity", "task"],
                        "description": "日程类型",
                    },
                    "remind_minutes": {"type": "integer", "description": "提前多少分钟提醒，默认 60"},
                },
                "required": ["title", "start_at"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_schedule",
            "description": "修改已有日程的时间、地点或标题。需要先知道日程 id。",
            "parameters": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "title": {"type": "string"},
                    "start_at": {"type": "string", "description": "YYYY-MM-DD HH:MM"},
                    "location": {"type": "string"},
                    "status": {"type": "string", "enum": ["active", "done", "cancelled"]},
                },
                "required": ["id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_knowledge",
            "description": "检索校园健康知识库：营养饮食、运动体测、睡眠作息、心理健康、常见病与急救、天气应对、校园规定、课程与AI知识。凡是需要给健康建议、引用校园规定、解释课程概念的问题，都必须先调用它。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "检索关键词，用规范表述，例如「失眠 睡眠卫生」"},
                },
                "required": ["query"],
            },
        },
    },
]


# ---------------- 工具实现 ----------------

def _norm_dt(value: str, default_hour: int = 9) -> str:
    """把模型给的时间字符串归一成 'YYYY-MM-DD HH:MM'。"""
    value = (value or "").strip().replace("T", " ").replace("/", "-")
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(value, fmt)
            if fmt == "%Y-%m-%d":
                dt = dt.replace(hour=default_hour)
            return dt.strftime("%Y-%m-%d %H:%M")
        except ValueError:
            continue
    raise ValueError(f"无法识别的时间格式：{value}（需要 YYYY-MM-DD HH:MM）")


def tool_get_weather(args: dict, user_id: int) -> dict:
    days = int(args.get("days") or 3)
    data = weather.forecast(days)
    items = data["days"]
    return {
        "source": data.get("source"),
        "stale": data.get("stale", False),
        "city": "广州",
        "days": [
            {
                "date": it["date"],
                "weekday": it["weekday"],
                "text": it["text"],
                "tmin": it["tmin"],
                "tmax": it["tmax"],
                "pop": weather.rain_probability(it),
                "wind": it["wind"],
            }
            for it in items
        ],
        "alerts": weather.detect_alerts(items),
    }


def tool_list_schedule(args: dict, user_id: int) -> dict:
    days = int(args.get("days") or 7)
    start = datetime.now().replace(second=0, microsecond=0)
    end = start + timedelta(days=days)
    rows = db.list_schedules(
        user_id,
        start.strftime("%Y-%m-%d %H:%M"),
        end.strftime("%Y-%m-%d %H:%M"),
    )
    return {
        "count": len(rows),
        "items": [
            {
                "id": r["id"],
                "title": r["title"],
                "type": r["type"],
                "start_at": r["start_at"],
                "location": r["location"],
            }
            for r in rows
        ],
    }


def tool_add_schedule(args: dict, user_id: int) -> dict:
    title = (args.get("title") or "").strip()
    if not title:
        raise ValueError("缺少事件标题")
    start_at = _norm_dt(args.get("start_at") or "")
    end_at = _norm_dt(args["end_at"]) if args.get("end_at") else None
    if end_at and end_at < start_at:
        end_at = None
    sid = db.add_schedule(
        user_id,
        title,
        start_at,
        end_at=end_at,
        location=(args.get("location") or None),
        type_=args.get("type") or "task",
        remind_minutes=int(args.get("remind_minutes") or 60),
    )
    return {"ok": True, "id": sid, "title": title, "start_at": start_at}


def tool_update_schedule(args: dict, user_id: int) -> dict:
    sid = int(args.get("id") or 0)
    if not sid:
        raise ValueError("缺少日程 id")
    fields = {}
    if args.get("title"):
        fields["title"] = args["title"]
    if args.get("start_at"):
        fields["start_at"] = _norm_dt(args["start_at"])
    if args.get("location"):
        fields["location"] = args["location"]
    if args.get("status"):
        fields["status"] = args["status"]
    ok = db.update_schedule(sid, user_id, fields)
    return {"ok": ok, "id": sid, "changed": list(fields)}


def tool_search_knowledge(args: dict, user_id: int) -> dict:
    query = (args.get("query") or "").strip()
    if not query:
        raise ValueError("缺少检索关键词")
    context, hits = rag.answer_context(query)
    if not hits:
        return {"found": False, "message": "知识库里没有相关资料，不要编造"}
    return {
        "found": True,
        "context": context,
        "sources": [
            {"doc": h["doc"], "section": h["section"], "score": h["score"]}
            for h in hits
        ],
    }


_IMPL = {
    "get_weather": tool_get_weather,
    "list_schedule": tool_list_schedule,
    "add_schedule": tool_add_schedule,
    "update_schedule": tool_update_schedule,
    "search_knowledge": tool_search_knowledge,
}


def dispatch(name: str, raw_args: str | dict, user_id: int) -> dict:
    """执行工具，任何异常都转成结构化错误回给模型，而不是抛出去。"""
    fn = _IMPL.get(name)
    if not fn:
        return {"error": f"没有名为 {name} 的工具"}
    try:
        args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
        if not isinstance(args, dict):
            raise ValueError("参数必须是对象")
        result = fn(args, user_id)
        text = json.dumps(result, ensure_ascii=False)
        if len(text) > 2000:
            return {"truncated": True, "preview": text[:2000]}
        return result
    except (ValueError, TypeError, KeyError) as e:
        return {"error": f"参数有问题：{e}"}
    except Exception as e:
        return {"error": f"工具执行失败：{type(e).__name__}: {e}"}
