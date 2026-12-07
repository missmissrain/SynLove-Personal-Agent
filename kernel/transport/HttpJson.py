"""功能：共享 HTTP 客户端，承载 JSON 和二进制业务请求。

注册参数 base 为固定源站、token 为内存凭据、timeout 为默认秒数、limit 为默认字节上限；
默认禁用代理与重定向，不输出令牌与正文。path 传入绝对 URL 时忽略 base。
opener 允许调用方注入已配置 TLS 校验的 opener，用于固定证书的中转链路。
tls_context 可选，用于指定保持证书验证的 SSLContext。
本模块不读文件、不读环境变量，凭据由调用方从维护类取得后传入。
"""

import json
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_LIMIT = 1024 * 1024


def split_url(url):
    """url 为配置地址；统一解析协议、主机、IPv6、端口与路径，不发出请求。"""
    return urllib.parse.urlsplit(url)


def query_path(path, fields):
    """path 为固定接口路径，fields 为查询参数；编码参数后返回完整路径。"""
    return path + "?" + urllib.parse.urlencode(fields)


def path_segment(value):
    """value 为一个路径段的文本；编码保留字符，防止参数改变 URL 路由。"""
    return urllib.parse.quote(str(value), safe="")


def query_fields(query, limit=16):
    """query 为客户端查询串，limit 为参数个数上限；只接受字段唯一的参数。"""
    pairs = urllib.parse.parse_qsl(query, keep_blank_values=True, max_num_fields=limit)
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("查询参数重复")
    return fields


def query_values(query):
    """query 为已有 HTTP 路由的查询串；保留同名参数的值列表，忽略空值以兼容现有协议。"""
    return urllib.parse.parse_qs(query)


def encode_json(data):
    """data 为待提交对象；None 表示无正文，其余按 UTF-8 编码且不转义中文。"""
    return None if data is None else json.dumps(data, ensure_ascii=False).encode("utf-8")


def decode_json(raw, limit=None, message="响应过大"):
    """raw 为响应字节；limit 为字节上限，超过即报错，返回解析后的对象。"""
    if limit is not None and len(raw) > limit:
        raise ValueError(message)
    return json.loads(raw)


class JsonHttpClient:
    """固定源站与鉴权方式的 JSON 请求客户端。"""

    def __init__(self, base="", token="", timeout=15.0, limit=DEFAULT_LIMIT,
                 require_ok=False, error_message="服务拒绝请求", proxy=False,
                 redirect=False, headers=None, opener=None, tls_context=None):
        """base/token 为源站与凭据；timeout/limit 为默认等待与上限；require_ok 决定是否校验 ok 字段。"""
        self.base = (base or "").rstrip("/")
        self.token = token
        self.timeout = float(timeout)
        self.limit = int(limit)
        self.require_ok = require_ok
        self.error_message = error_message
        self.headers = dict(headers or {})
        self.opener = opener if opener is not None else self._build_opener(proxy, redirect, tls_context)

    @staticmethod
    def _build_opener(proxy, redirect, tls_context=None):
        """proxy/redirect 决定代理和跳转；tls_context 为客户端验证上下文。"""
        handlers = []
        if not proxy:
            handlers.append(urllib.request.ProxyHandler({}))
        if tls_context is not None:
            handlers.append(urllib.request.HTTPSHandler(context=tls_context))
        opener = urllib.request.build_opener(*handlers)
        if not redirect:
            for handler in opener.handlers:
                if isinstance(handler, urllib.request.HTTPRedirectHandler):
                    handler.redirect_request = lambda *args, **kwargs: None
        return opener

    def request_json(self, method, path, data=None, timeout=None, limit=None, token=None,
                     headers=None, require_ok=None, message=None):
        """method/path/data 为请求内容；timeout/limit/token/headers 可覆盖默认；返回解析后的对象。"""
        raw = self.request_bytes(method, path, encode_json(data), timeout, limit, token, headers, message)
        result = decode_json(raw)
        if (self.require_ok if require_ok is None else require_ok) and not result.get("ok"):
            raise RuntimeError(self.error_message)
        return result

    def request_bytes(self, method, path, body=None, timeout=None, limit=None, token=None,
                      headers=None, message=None, safe_errors=False, read_retries=0):
        """method/path/body 为请求；message 为超限说明；safe_errors 只报告状态码。

        timeout/limit/token/headers 可覆盖默认值；read_retries 只允许 GET 重连。
        """
        _, raw = self.request_response(method, path, body, timeout, limit, token,
                                       headers, message, safe_errors, read_retries)
        return raw

    def request_response(self, method, path, body=None, timeout=None, limit=None, token=None,
                         headers=None, message=None, safe_errors=False, read_retries=0,
                         accept_errors=False):
        """method/path/body 为请求，其他参数同 request_bytes；返回真实状态码与有界正文。

        accept_errors 为真时将 HTTP 错误响应作为结果交付，供健康探针读取诊断正文。
        网络、解码前大小检查和 GET 重试仍使用统一传输规则。
        """
        url = path if "://" in path else self.base + path
        wait = self.timeout if timeout is None else max(.001, float(timeout))
        cap = self.limit if limit is None else int(limit)
        merged = {"Content-Type": "application/json"}
        merged.update(self.headers)
        merged.update(headers or {})
        value = self.token if token is None else token
        if value is not None:
            merged["Authorization"] = "Bearer " + value
        request = urllib.request.Request(url, body, merged, method=method)
        attempts = 1 + max(0, read_retries) if method == "GET" else 1
        for attempt in range(attempts):
            try:
                with self.opener.open(request, timeout=wait) as response:
                    status = response.status
                    raw = response.read(cap + 1)
                break
            except urllib.error.HTTPError as error:
                if accept_errors:
                    with error:
                        status = error.code
                        raw = error.read(cap + 1)
                    break
                if not safe_errors:
                    raise
                with error:
                    raise RuntimeError(f"服务返回HTTP {error.code}") from None
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                if attempt == attempts - 1:
                    raise
                time.sleep(attempt + 1)
        if len(raw) > cap:
            error_type = RuntimeError if safe_errors else ValueError
            raise error_type(message or "响应过大")
        return status, raw
