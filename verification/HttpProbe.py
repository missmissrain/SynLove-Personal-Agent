"""能力探测用 HTTP 客户端。

功能：统一 HTTP 访问（强制绕过系统代理、统一超时与 JSON 解析），避免各探测器重复实现。
注册参数：timeout 为默认超时秒数，默认 8 秒。
"""

import json
import urllib.error
import urllib.request


class HttpProbe:
    """只读为主的 HTTP 访问器。"""

    def __init__(self, timeout=8):
        """timeout 为默认请求超时；服务器环境带代理变量时必须显式绕过。"""
        self.timeout = timeout
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get_json(self, url, timeout=None):
        """url 为目标地址；返回 (status, data, error)，error 为文本或空串。"""
        return self._request(url, None, None, timeout)

    def post_json(self, url, payload, headers=None, timeout=None):
        """url 为目标地址，payload 为字典；返回 (status, data, error)。"""
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return self._request(url, body, headers or {"Content-Type": "application/json"}, timeout)

    def _request(self, url, body, headers, timeout):
        """url 为目标地址，body 为字节或 None；返回 (status, data, error)。"""
        request = urllib.request.Request(url, data=body, headers=headers or {},
                                         method="POST" if body is not None else "GET")
        try:
            with self.opener.open(request, timeout=timeout or self.timeout) as response:
                raw = response.read()
                return response.status, self._decode(raw), ""
        except urllib.error.HTTPError as error:
            raw = error.read()
            return error.code, self._decode(raw), "HTTP %d" % error.code
        except Exception as error:  # noqa: BLE001 —— 网络类异常统一转成文本
            return 0, None, "%s: %s" % (type(error).__name__, str(error)[:160])

    @staticmethod
    def _decode(raw):
        """raw 为响应字节；尽量解析 JSON，失败返回文本。"""
        text = raw.decode("utf-8", "replace")
        try:
            return json.loads(text)
        except Exception:
            return text[:800]
