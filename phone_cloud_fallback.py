"""Category-only fallback for text-based QDC adapters that use a local LLM."""
import json
import re
from urllib.error import HTTPError
from urllib.request import Request, build_opener

from qdc_notify import NoRedirect, endpoint

SAFE_PHRASES = {
    "快递": "好的，请说明快递事项。",
    "营销": "谢谢，目前不需要推销服务。",
    "紧急": "如果有紧急危险，请立即联系当地紧急服务。",
    "其他": "好的，请简要说明您的来意。",
}


def fallback(category, *, url=None, api_key=None, model=None, protocol="gemini", opener=None):
    category = category if isinstance(category, str) and category in SAFE_PHRASES else "其他"
    safe = SAFE_PHRASES[category]
    if not url or not api_key or not model:
        return safe, "local_generic"
    try:
        url = endpoint(url)
        instruction = "仅回复一句不超过28字的通用话术。勿猜测机主资料，勿承诺已经执行操作。"
        prompt = f"{instruction} 类别：{category}。请礼貌简短回复。"
        headers = {"Content-Type": "application/json"}
        if protocol == "gemini":
            from urllib.parse import quote, urlsplit
            parsed = urlsplit(url)
            if (parsed.path not in ("", "/") or parsed.query or not re.fullmatch(r"[a-zA-Z0-9_.-]+", model)):
                raise ValueError("invalid Gemini API base or model")
            url = url.rstrip("/") + "/v1beta/models/" + quote(model, safe="") + ":generateContent"
            headers["x-goog-api-key"] = api_key
            payload = {"contents": [{"parts": [{"text": prompt}]}],
                       "generationConfig": {"temperature": 0, "maxOutputTokens": 128}}
        elif protocol == "openai":
            headers["Authorization"] = "Bearer " + api_key
            payload = {"model": model, "messages": [{"role": "user", "content": prompt}],
                       "temperature": 0, "max_tokens": 80, "stream": False}
        else:
            raise ValueError("unknown fallback protocol")
        request = Request(url, json.dumps(payload, ensure_ascii=False).encode(), headers, method="POST")
        opener = opener or build_opener(NoRedirect())
        with opener.open(request, timeout=4) as response:
            raw = response.read(32769)
        if len(raw) > 32768:
            raise ValueError("oversized fallback completion")
        data = json.loads(raw)
        if protocol == "gemini":
            reply = data["candidates"][0]["content"]["parts"][0]["text"].strip()
        else:
            reply = data["choices"][0]["message"]["content"].strip()
        if not 2 <= len(reply) <= 28 or re.search(r"\d|[\r\n<>\{\}]|成功|已(?:经)?(?:通知|联系|转达|安排|接通|转接)", reply):
            raise ValueError("invalid fallback completion")
        return reply, "cloud_generic"
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return safe, "local_generic"


def request_with_fallback(local_request, category, **fallback_config):
    """Keep the original local response unless the local server returns HTTP 503."""
    try:
        return local_request(), "local_llm"
    except HTTPError as exc:
        if exc.code != 503:
            raise
    return fallback(category, **fallback_config)
