"""HTTP 服务（标准库 http.server，零依赖）。

接口：
    GET  /                    前端页面
    GET  /api/brief           天气 + 今日日程（首屏卡片）
    POST /api/chat            对话（Agent 主循环）
    GET  /api/schedules       日程列表
    POST /api/schedules       新增日程
    POST /api/schedules/<id>  修改日程
    DELETE /api/schedules/<id> 取消日程
    GET  /api/stats           调用量与 token 用量
"""

import json
import mimetypes
import re
import threading
import traceback
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import agent
import db
import llm
import rag
import reminder
import weather
from config import WEB_DIR, settings

USER_ID = settings.DEFAULT_USER_ID


class Handler(BaseHTTPRequestHandler):
    server_version = "XiaobuAgent/0.1"

    # ---------- 基础工具 ----------
    def _json(self, data, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        raw = self.rfile.read(length).decode("utf-8", "ignore")
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}

    def _static(self, path: str) -> None:
        rel = path.lstrip("/")
        if rel in ("", "index.html"):
            rel = "index.html"
        target = (WEB_DIR / rel).resolve()
        if not str(target).startswith(str(WEB_DIR.resolve())) or not target.is_file():
            self._json({"error": "not found"}, 404)
            return
        mime = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if mime.startswith("text/") or mime in ("application/javascript", "application/json"):
            mime += "; charset=utf-8"
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):  # 精简访问日志
        print(f"[{datetime.now():%H:%M:%S}] {self.address_string()} {fmt % args}")

    # ---------- 路由 ----------
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/health":
                self._json({"ok": True, "model": settings.MODEL,
                            "kb": rag.stats()})
            elif path == "/api/brief":
                self._json(self._brief())
            elif path == "/api/schedules":
                days = int((parse_qs(parsed.query).get("days") or ["7"])[0])
                self._json(self._schedules(days))
            elif path == "/api/stats":
                self._json(self._stats())
            elif path == "/api/kb":
                q = (parse_qs(parsed.query).get("q") or [""])[0]
                if not q:
                    self._json({"error": "缺少 q 参数"}, 400)
                else:
                    self._json({"query": q, "hits": rag.search(q, 5)})
            elif path == "/api/notifications":
                self._json({"items": db.recent_reminders(hours=24, limit=8)})
            elif path.startswith("/api/"):
                self._json({"error": "not found"}, 404)
            else:
                self._static(path)
        except Exception as e:
            traceback.print_exc()
            self._json({"error": f"服务端错误：{type(e).__name__}"}, 500)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/chat":
                data = self._read_json()
                text = (data.get("message") or "").strip()
                if not text:
                    self._json({"error": "消息不能为空"}, 400)
                    return
                session = data.get("session_id") or "default"
                try:
                    result = agent.handle(USER_ID, session, text)
                except llm.LLMError as e:
                    # 大模型抖动时给用户一句人话，而不是 500
                    self._json({"reply": f"我这边刚刚有点卡（{e}），你再发一次试试？",
                                "trace": [], "alerts": [], "degraded": True})
                else:
                    self._json(result)
            elif path == "/api/schedules":
                self._json(self._create_schedule(self._read_json()))
            elif path == "/api/reminder/tick":
                created = reminder.tick()
                self._json({"created": created, "count": len(created)})
            elif re.fullmatch(r"/api/schedules/\d+", path):
                sid = int(path.rsplit("/", 1)[1])
                data = self._read_json()
                ok = db.update_schedule(sid, USER_ID, data)
                self._json({"ok": ok})
            else:
                self._json({"error": "not found"}, 404)
        except Exception as e:
            traceback.print_exc()
            self._json({"error": f"服务端错误：{type(e).__name__}"}, 500)

    def do_DELETE(self) -> None:
        path = urlparse(self.path).path
        m = re.fullmatch(r"/api/schedules/(\d+)", path)
        if not m:
            self._json({"error": "not found"}, 404)
            return
        ok = db.update_schedule(int(m.group(1)), USER_ID, {"status": "cancelled"})
        self._json({"ok": ok})

    # ---------- 业务 ----------
    def _brief(self) -> dict:
        today = datetime.now()
        result = {"now": today.strftime("%Y-%m-%d %H:%M"), "alerts": [], "days": [],
                  "source": None, "stale": False, "error": None}
        try:
            data = weather.forecast(3)
            result["days"] = data["days"]
            result["source"] = data.get("source")
            result["stale"] = data.get("stale", False)
            result["alerts"] = weather.detect_alerts(data["days"])
        except Exception as e:
            result["error"] = str(e)
        result["schedules"] = self._schedules(2)["items"]
        return result

    def _schedules(self, days: int) -> dict:
        start = datetime.now().replace(second=0, microsecond=0)
        end = start + timedelta(days=days)
        rows = db.list_schedules(
            USER_ID, start.strftime("%Y-%m-%d %H:%M"), end.strftime("%Y-%m-%d %H:%M"))
        return {"count": len(rows), "items": rows}

    def _create_schedule(self, data: dict) -> dict:
        title = (data.get("title") or "").strip()
        start = (data.get("start_at") or "").strip()
        if not title or not start:
            return {"error": "title 和 start_at 必填"}
        sid = db.add_schedule(
            USER_ID, title, start,
            end_at=data.get("end_at") or None,
            location=data.get("location") or None,
            type_=data.get("type") or "task",
            remind_minutes=int(data.get("remind_minutes") or 60),
        )
        return {"ok": True, "id": sid}

    def _stats(self) -> dict:
        rows = db.query(
            "SELECT COUNT(*) n, SUM(prompt_tokens) p, SUM(completion_tokens) c,"
            " AVG(latency_ms) l FROM usage_log")
        r = dict(rows[0]) if rows else {}
        return {
            "calls": r.get("n") or 0,
            "prompt_tokens": r.get("p") or 0,
            "completion_tokens": r.get("c") or 0,
            "avg_latency_ms": round(r.get("l") or 0),
            "knowledge": rag.stats(),
        }


def main() -> None:
    db.init_db(seed=True)
    if not settings.API_KEY:
        print("⚠️  未检测到 DEEPSEEK_API_KEY，聊天接口会报错。")
        print("   请填写 course-design/setup/.env 后重启。")
    server = ThreadingHTTPServer((settings.HOST, settings.PORT), Handler)
    threading.Thread(target=reminder.run_forever, daemon=True).start()
    print(f"小步已启动： http://{settings.HOST}:{settings.PORT}")
    print(f"数据库：{settings.DB_PATH}")
    print("按 Ctrl+C 停止")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
