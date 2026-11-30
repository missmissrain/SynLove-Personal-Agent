"""
功能：调用 OpenCode serve 的会话 API，作为 OpenAI 兼容适配器的上游客户端。
实现：每条请求创建独立会话并发送文本；不持久化请求正文，不接受任意 URL。
注册参数：base_url 为 OpenCode serve 地址，默认 http://127.0.0.1:4096。
"""

import json
import urllib.request


class OpenCodeClient:
    """OpenCode 上游 API 的最小客户端。"""

    def __init__(self, base_url="http://127.0.0.1:4096"):
        """base_url 为本机或受信任隧道中的 OpenCode serve 地址。"""
        self.base_url = str(base_url).rstrip("/")
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _call(self, method, path, payload=None, timeout=180):
        """method/path/payload 为 HTTP 请求；返回解码后的 JSON 对象。"""
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        with self.opener.open(request, timeout=timeout) as response:
            raw = response.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError("OpenCode 响应超过 8 MiB")
        return json.loads(raw.decode("utf-8")) if raw else {}

    def chat(self, prompt):
        """prompt 为合并后的对话文本；返回 OpenCode 助手的文本正文。"""
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("OpenCode 输入不能为空")
        session = self._call("POST", "/session", {"title": "Codex API Adapter"}, timeout=30)
        session_id = session.get("id") if isinstance(session, dict) else None
        if not session_id:
            raise RuntimeError("OpenCode 未返回会话 ID")
        message = self._call("POST", "/session/%s/message" % session_id,
                             {"parts": [{"type": "text", "text": prompt}]}, timeout=300)
        return self._extract_text(message)

    @staticmethod
    def _extract_text(message):
        """message 为 OpenCode 消息响应；返回所有 text part 拼接后的正文。"""
        parts = message.get("parts") if isinstance(message, dict) else None
        if not isinstance(parts, list):
            return ""
        return "".join(str(part.get("text") or "") for part in parts
                       if isinstance(part, dict) and part.get("type") == "text").strip()
