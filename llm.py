"""DeepSeek（OpenAI 兼容）客户端：只依赖标准库。

职责：发请求、超时重试、记录 token 用量（报告的成本分析要用）。
"""

import json
import time
import urllib.error
import urllib.request

import db
from config import settings


class LLMError(RuntimeError):
    """对外暴露的友好错误，HTTP 层会转成提示语而不是 500。"""


def _post(payload: dict, timeout: int) -> dict:
    req = urllib.request.Request(
        settings.BASE_URL + "/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + settings.API_KEY,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "ignore"))


def chat(messages: list[dict], tools: list[dict] | None = None,
         temperature: float = 0.3, max_tokens: int = 900,
         retries: int = 2) -> dict:
    """返回 assistant message（含 content / tool_calls）。"""
    if not settings.API_KEY:
        raise LLMError("服务端未配置大模型密钥，请联系管理员")

    payload = {
        "model": settings.MODEL,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    last_err = ""
    for attempt in range(retries + 1):
        t0 = time.time()
        try:
            data = _post(payload, settings.LLM_TIMEOUT)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "ignore")[:300]
            last_err = f"HTTP {e.code}: {body}"
            if e.code in (429, 500, 502, 503, 504, 520, 522, 524) and attempt < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise LLMError(f"大模型接口返回错误（{e.code}），请稍后重试")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last_err = f"{type(e).__name__}: {e}"
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise LLMError("连不上大模型服务，请检查网络或稍后重试")

        latency = int((time.time() - t0) * 1000)
        usage = data.get("usage") or {}
        try:
            db.log_usage(
                data.get("model", settings.MODEL),
                usage.get("prompt_tokens", 0),
                usage.get("completion_tokens", 0),
                latency,
            )
        except Exception:
            pass  # 记账失败不能影响主流程
        choices = data.get("choices") or []
        if not choices:
            raise LLMError("大模型返回为空")
        return choices[0]["message"]

    raise LLMError(f"大模型调用失败：{last_err}")
