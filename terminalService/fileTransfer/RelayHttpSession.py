"""功能：终端与中继服务复用 VPS HTTPS 连接发送控制请求和原始附件。

实现：固定源站和 TLS 策略，失败关闭连接，由上层核对请求号。
注册参数：config 为私有中继配置；context 为已校验 CA 的 SSL 上下文，默认 15 秒且不重放请求。
"""
import http.client
import json
import threading
from urllib.parse import urlsplit

from kernel.transport.HttpJson import decode_json, encode_json


class RelayHttpSession:
    """固定受信源站、禁用代理与重定向，失败关闭连接，由上层按原请求号核对。"""

    def __init__(self, config, context):
        """config/context指定唯一VPS和TLS证书策略；只允许显式测试使用明文回环。"""
        self.url = urlsplit(config["relayURL"])
        if self.url.scheme != "https" and not config.get("allowLocalTest"):
            raise ValueError("生产中转必须使用HTTPS")
        if self.url.username or self.url.password or self.url.query or self.url.fragment:
            raise ValueError("中继地址格式无效")
        self.context, self.token = context, config["relayToken"]
        self.conn = None
        self.lock = threading.Lock()

    def request_data(self, method, path, data=None, content_type="application/json", timeout=15, limit=10*1024*1024):
        """method/path/data为固定源站请求；timeout/limit限制等待和响应，不自动重试写入。"""
        with self.lock:
            try:
                if self.conn is None:
                    kind = http.client.HTTPSConnection if self.url.scheme == "https" else http.client.HTTPConnection
                    args = {"context": self.context} if self.url.scheme == "https" else {}
                    self.conn = kind(self.url.hostname, self.url.port, timeout=timeout, **args)
                self.conn.timeout = timeout
                if self.conn.sock:
                    self.conn.sock.settimeout(timeout)
                self.conn.request(method, self.url.path.rstrip("/") + path, body=data,
                    headers={"Authorization": "Bearer " + self.token, "Content-Type": content_type})
                response = self.conn.getresponse()
                raw = response.read(limit + 1)
                if len(raw) > limit:
                    raise ValueError("中继响应超过限制")
                if response.status >= 400:
                    raise RuntimeError("中继HTTP状态：" + str(response.status))
                return raw
            except Exception:
                if self.conn:
                    self.conn.close()
                self.conn = None
                raise

    def request_json(self, method, path, data=None, timeout=15):
        """method/path/data为控制请求；只编码小型元数据，不把文件转为Base64。"""
        raw = encode_json(data)
        return decode_json(self.request_data(method, path, raw, timeout=timeout,
                                             limit=1024*1024))

    def close(self):
        """无参数；释放持久连接，后续请求可重新建立。"""
        with self.lock:
            if self.conn:
                self.conn.close()
            self.conn = None
