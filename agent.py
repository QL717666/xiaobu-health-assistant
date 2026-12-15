"""Agent 主循环：上下文注入 → function calling 多轮 → 结果落库。

为什么自己做循环而不是用框架：
- 零依赖，检查现场双击就能跑；
- 每一步工具调用都能记录，报告里的"工具调用链"和失败案例分析直接取日志。
"""

import json
from datetime import datetime, timedelta

import db
import llm
import prompts
import tools
import weather

MAX_STEPS = 5


def build_brief(user_id: int) -> tuple[str, list[dict]]:
    """把天气与日程压缩成给模型看的一小段状态，减少一次工具往返。"""
    lines = []
    alerts: list[dict] = []
    try:
        data = weather.forecast(3)
        items = data["days"]
        alerts = weather.detect_alerts(items)
        lines.append("天气：" + "；".join(weather.summary_line(it) for it in items[:2]))
    except Exception:
        lines.append("天气：暂不可用")

    try:
        now = datetime.now()
        rows = db.list_schedules(
            user_id,
            now.strftime("%Y-%m-%d %H:%M"),
            (now + timedelta(days=2)).strftime("%Y-%m-%d %H:%M"),
        )
        if rows:
            lines.append("未来两天日程：" + "；".join(
                f"{r['start_at']} {r['title']}" for r in rows[:5]))
        else:
            lines.append("未来两天日程：无")
    except Exception:
        lines.append("日程：暂不可用")

    if alerts:
        lines.append("已检测到的天气提醒：" + "；".join(a["text"] for a in alerts))
    return "\n".join(lines), alerts


def handle(user_id: int, session_id: str, text: str) -> dict:
    user = db.get_user(user_id)
    brief, alerts = build_brief(user_id)
    system = prompts.build_system_prompt(user, brief)

    messages = [{"role": "system", "content": system}]
    messages += db.recent_messages(user_id, session_id, limit=6)
    messages.append({"role": "user", "content": text})

    db.log_message(user_id, session_id, "user", text)

    trace: list[dict] = []
    reply = ""
    for _ in range(MAX_STEPS):
        msg = llm.chat(messages, tools=tools.TOOLS)
        tool_calls = msg.get("tool_calls") or []
        if not tool_calls:
            reply = (msg.get("content") or "").strip()
            break

        messages.append({
            "role": "assistant",
            "content": msg.get("content") or "",
            "tool_calls": tool_calls,
        })
        for call in tool_calls:
            fn = call.get("function") or {}
            name = fn.get("name", "")
            raw = fn.get("arguments") or "{}"
            result = tools.dispatch(name, raw, user_id)
            trace.append({"name": name, "args": raw, "result": result})
            messages.append({
                "role": "tool",
                "tool_call_id": call.get("id"),
                "content": json.dumps(result, ensure_ascii=False)[:2000],
            })
    else:
        reply = "这个问题我查了几轮还是没弄明白，你换个说法再问我一次？"

    if not reply:
        reply = "我没太理解，你换个说法再问一遍？"

    db.log_message(user_id, session_id, "assistant", reply, tool_calls=trace or None)
    return {
        "reply": reply,
        "trace": trace,
        "alerts": alerts,
        "session_id": session_id,
    }
