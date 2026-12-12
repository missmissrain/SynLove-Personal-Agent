"""OpenAI 风格微服务客户端。ServiceClient 接收服务配置，不持有模型或本地进程。

TTS 返回音频字节，ASR 上传文件字节；没有服务端路径依赖。默认限制音频 32 MiB，
禁止重定向以免把 Authorization 带到其他主机；错误不回显请求正文或密钥。
"""

import json
import mimetypes
import threading
import uuid
from pathlib import Path
from kernel.transport.BinaryHttpClient import BinaryHttpClient
from kernel.security.ServiceCredential import ServiceCredential
from kernel.security.ServiceTls import ServiceTls

MAX_AUDIO = 32 * 1024 * 1024


class ServiceClient:
    """提供有超时、有大小限制的音频微服务请求。"""

    def __init__(self, config):
        """config 为 ServiceCatalog.get_service 的结果，密钥按每次请求读取环境。"""
        self.config = config

    def request(self, path, body=None, content_type=None, limit=MAX_AUDIO):
        """path 为 API 相对路径；body 为字节；limit 为完整响应字节上限；返回字节与 MIME。"""
        cfg = self.config
        if cfg.get("management") == "disabled":
            raise RuntimeError("服务已禁用")
        headers = {}
        if content_type:
            headers["Content-Type"] = content_type
        key = ServiceCredential.resolve_key(cfg)
        if key:
            headers["Authorization"] = "Bearer " + key
        transport = BinaryHttpClient(
            cfg["baseURL"], cfg["timeoutSeconds"], headers,
            tls_context=ServiceTls.create_context(cfg),
            proxy=not BinaryHttpClient.is_loopback(cfg.get("baseURL", "")),
        )
        return transport.request(path, body, content_type, limit)

    def request_stream(self, path, body=None, content_type=None, limit=MAX_AUDIO):
        """path为API相对路径；返回可迭代响应、响应头和关闭函数，供PCM/SSE边收边处理。"""
        cfg = self.config
        if cfg.get("management") == "disabled":
            raise RuntimeError("服务已禁用")
        headers = {}
        if content_type:
            headers["Content-Type"] = content_type
        key = ServiceCredential.resolve_key(cfg)
        if key:
            headers["Authorization"] = "Bearer " + key
        transport = BinaryHttpClient(
            cfg["baseURL"], cfg["timeoutSeconds"], headers,
            tls_context=ServiceTls.create_context(cfg),
            proxy=not BinaryHttpClient.is_loopback(cfg.get("baseURL", "")),
        )
        return transport.request_stream(path, body, content_type, limit)

    def health(self):
        """无参数；读取服务健康状态，作为TTS/ASR预热探针，不生成音频。"""
        data, _ = self.request("/health", limit=128 * 1024)
        return json.loads(data)

    def synthesize(self, text, **options):
        """text 为待合成文字；options 为音色或 Breeze 扩展参数；返回音频字节与格式。"""
        fmt = self.config.get("format", "wav")
        payload = {"model": self.config["model"], "input": text,
                   "voice": self.config.get("voice", "default"), "response_format": fmt}
        if self.config.get("dialect") == "breeze":
            payload.update(options)
        else:
            if options.get("refAudioBase64"):
                raise ValueError("参考音频上传需要 dialect=breeze，标准 TTS 不支持此扩展")
            payload.update({key: value for key, value in options.items()
                            if key in ("voice", "response_format", "speed")})
        data, mime = self.request("/audio/speech", json.dumps(payload).encode("utf-8"), "application/json")
        if not data or not mime.startswith("audio/"):
            raise ValueError("TTS 未返回音频字节")
        return data, fmt

    def synthesize_stream(self, text, on_chunk=None, cancel_event=None, **options):
        """text为待合成文字；on_chunk收到增量；cancel_event可为线程事件或回调，触发后关闭响应。

        取消监视在独立守护线程中执行，避免底层 ``read1`` 阻塞时必须等下一帧
        才能看到取消；响应关闭后由当前线程收敛为明确的 ``cancelled`` 结果。
        """
        def is_cancelled():
            """无参数；读取事件或回调形式的取消信号，异常信号按已取消处理。"""
            try:
                if callable(cancel_event):
                    return bool(cancel_event())
                return bool(cancel_event is not None and cancel_event.is_set())
            except Exception:
                return True

        if is_cancelled():
            return {"format": None, "firstChunk": b"", "bytes": 0,
                    "sampleRate": 24000, "cancelled": True}
        fmt = self.config.get("streamFormat", "pcm")
        payload = {"model": self.config["model"], "input": text,
                   "voice": self.config.get("voice", "default"),
                   "response_format": fmt, "stream": True, "stream_format": "audio"}
        if self.config.get("dialect") == "breeze":
            payload.update(options)
        data, headers, close = self.request_stream(
            self.config.get("streamPath", "/audio/speech"),
            json.dumps(payload).encode("utf-8"), "application/json")
        first = b""
        total = 0
        close_lock = threading.Lock()
        closed = False

        def close_once():
            """无参数；幂等关闭底层响应，避免取消监视与 finally 重复关闭。"""
            nonlocal closed
            with close_lock:
                if closed:
                    return
                closed = True
            close()

        stop_watch = threading.Event()

        def watch_cancel():
            """无参数；轮询取消信号，及时关闭底层 HTTP 响应以打断阻塞读取。"""
            while not stop_watch.wait(0.01):
                if is_cancelled():
                    try:
                        close_once()
                    finally:
                        return

        watcher = None
        if cancel_event is not None:
            watcher = threading.Thread(target=watch_cancel,
                                       name="model-stream-cancel", daemon=True)
            watcher.start()
        try:
            for chunk in data:
                if is_cancelled():
                    return {"format": headers.get_content_type(), "firstChunk": first,
                            "bytes": total, "sampleRate": int(headers.get("X-Sample-Rate", "24000")),
                            "cancelled": True}
                if not first:
                    first = chunk
                total += len(chunk)
                if on_chunk:
                    on_chunk(chunk)
        except Exception:
            if is_cancelled():
                return {"format": headers.get_content_type(), "firstChunk": first,
                        "bytes": total, "sampleRate": int(headers.get("X-Sample-Rate", "24000")),
                        "cancelled": True}
            raise
        finally:
            stop_watch.set()
            close_once()
            if watcher is not None and watcher is not threading.current_thread():
                watcher.join(timeout=0.2)
        if is_cancelled():
            return {"format": headers.get_content_type(), "firstChunk": first,
                    "bytes": total, "sampleRate": int(headers.get("X-Sample-Rate", "24000")),
                    "cancelled": True}
        if total <= 0:
            raise ValueError("TTS 流式接口未返回音频")
        return {"format": headers.get_content_type(), "firstChunk": first,
                "bytes": total, "sampleRate": int(headers.get("X-Sample-Rate", "24000")),
                "cancelled": False}

    def transcribe(self, path, language=None, vad_filter=None):
        """path 为调用机音频路径；language 为可选语言代码；上传真实内容并返回 JSON 转写。"""
        path = Path(path)
        if path.stat().st_size > MAX_AUDIO:
            raise ValueError("ASR 文件超过 32 MiB")
        boundary = uuid.uuid4().hex
        fields = {"model": self.config["model"]}
        if language:
            fields["language"] = language
        if vad_filter is not None and self.config.get("dialect") == "whisper":
            fields["vad_filter"] = "true" if vad_filter else "false"
        chunks = []
        for key, value in fields.items():
            chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        suffix = path.suffix if path.suffix.isascii() and path.suffix[1:].isalnum() else ".audio"
        chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="input{suffix}"\r\nContent-Type: {mime}\r\n\r\n'.encode())
        chunks += [path.read_bytes(), f"\r\n--{boundary}--\r\n".encode()]
        data, _ = self.request("/audio/transcriptions", b"".join(chunks),
                               "multipart/form-data; boundary=" + boundary, limit=2 * 1024 * 1024)
        result = json.loads(data)
        if not isinstance(result.get("text"), str) or result.get("ok") is False:
            raise ValueError("ASR 返回结构不正确")
        return result

    def chat(self, payload):
        """payload 为兼容 Chat Completions 的请求体；模型由注册表指定，返回 JSON 对象。"""
        body = {**payload, "model": self.config["model"]}
        data, _ = self.request("/chat/completions", json.dumps(body).encode("utf-8"),
                               "application/json", limit=4 * 1024 * 1024)
        result = json.loads(data)
        if not isinstance(result, dict) or not isinstance(result.get("choices"), list):
            raise ValueError("LLM 返回结构不正确")
        return result
