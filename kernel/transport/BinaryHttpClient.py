"""功能：承载模型、语音和文件类服务的二进制及流式 HTTP 请求。

实现：统一回环代理禁用、TLS 上下文、禁止跳转、响应大小限制和 HTTP 错误处理；
业务客户端只传入已解析的地址、请求头和 TLS 参数，不在业务层导入 urllib。
注册参数：base_url 为服务源站；timeout 为秒数；headers 为请求头；tls_context 为可选 TLS 上下文；
proxy 为是否允许系统代理；redirect 为是否允许重定向。
"""

import socket
import urllib.error
import urllib.parse
import urllib.request


class BinaryHttpClient:
    """公共二进制 HTTP 传输，支持完整响应与流式响应。"""

    def __init__(self, base_url, timeout=15, headers=None, tls_context=None, proxy=False, redirect=False):
        """base_url 为服务源站；timeout 为请求超时；headers 为默认头；其余参数控制 TLS、代理和跳转。"""
        self.base_url = str(base_url).rstrip("/")
        self.timeout = float(timeout)
        self.headers = dict(headers or {})
        handlers = []
        if not proxy:
            handlers.append(urllib.request.ProxyHandler({}))
        if tls_context is not None:
            handlers.append(urllib.request.HTTPSHandler(context=tls_context))
        self.opener = urllib.request.build_opener(*handlers)
        if not redirect:
            for handler in self.opener.handlers:
                if isinstance(handler, urllib.request.HTTPRedirectHandler):
                    handler.redirect_request = lambda *args, **kwargs: None

    @staticmethod
    def is_loopback(url):
        """url 为服务地址；返回是否为本机回环主机。"""
        host = (urllib.parse.urlsplit(str(url)).hostname or "").lower()
        return host in ("127.0.0.1", "localhost", "::1", "0.0.0.0")

    @staticmethod
    def origin_url(url):
        """url 为服务地址；返回仅保留协议、主机和端口的源站地址。"""
        value = urllib.parse.urlsplit(str(url))
        return urllib.parse.urlunsplit((value.scheme, value.netloc, "", "", ""))

    def _request(self, path, body, content_type, headers=None):
        """path/body/content_type 为相对路径、字节正文和 MIME；返回请求对象。"""
        url = str(path) if "://" in str(path) else self.base_url + str(path)
        values = dict(self.headers)
        values.update(headers or {})
        if content_type:
            values["Content-Type"] = content_type
        return urllib.request.Request(url, data=body, headers=values)

    def request(self, path, body=None, content_type=None, limit=32 * 1024 * 1024):
        """path/body/content_type 为请求内容；limit 为响应字节上限；返回 (bytes, MIME)。"""
        request = self._request(path, body, content_type)
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                data = response.read(int(limit) + 1)
                if len(data) > int(limit):
                    raise ValueError("服务响应超过大小上限")
                return data, response.headers.get_content_type()
        except urllib.error.HTTPError as error:
            raise RuntimeError(f"服务请求失败 HTTP {error.code}") from None

    def request_stream(self, path, body=None, content_type=None, limit=32 * 1024 * 1024,
                       headers=None):
        """path/body/content_type 为流式内容，headers 覆盖请求头；返回迭代器、响应头和关闭函数。"""
        request = self._request(path, body, content_type, headers)
        try:
            response = self.opener.open(request, timeout=self.timeout)
        except urllib.error.HTTPError as error:
            raise RuntimeError(f"服务请求失败 HTTP {error.code}") from None

        def chunks(chunk_size=8192):
            """chunk_size 为单次读取字节数；逐块读取并执行总大小限制。"""
            total = 0
            while True:
                data = response.read1(int(chunk_size))
                if not data:
                    break
                total += len(data)
                if total > int(limit):
                    raise ValueError("服务流式响应超过大小上限")
                yield data

        # BufferedReader 持锁等待读取。先关闭底层 socket 的收发，唤醒读取线程后再回收响应。
        raw = getattr(response.fp, "raw", None)
        stream_socket = getattr(raw, "_sock", None)

        def close():
            """无参数；允许调用者从其他线程打断流式读取。"""
            if stream_socket is not None:
                try:
                    stream_socket.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            response.close()

        return chunks(), response.headers, close

    def open_response(self, path, body=None, content_type=None, headers=None, method=None,
                      accept_errors=False):
        """path/body/content_type/headers/method 为流式上游请求；accept_errors为真时保留HTTP错误响应对象。"""
        request = self._request(path, body, content_type, headers)
        if method:
            request.method = str(method).upper()
        try:
            return self.opener.open(request, timeout=self.timeout)
        except urllib.error.HTTPError as error:
            if accept_errors:
                return error
            raise RuntimeError(f"服务请求失败 HTTP {error.code}") from None
