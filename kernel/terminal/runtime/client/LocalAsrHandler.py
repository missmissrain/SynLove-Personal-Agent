"""端侧识别HTTP边界：校验回环请求、解析音频并返回原模型的识别文本。

注册参数server.owner为LocalAsrServer实例；只接受2MiB以内的multipart录音。
"""
import io
import json
from email.parser import BytesParser
from email.policy import default
from http.server import BaseHTTPRequestHandler


class LocalAsrHandler(BaseHTTPRequestHandler):
    """仅处理本机识别请求，不记录音频正文、权重位置或访问凭据。"""

    def do_GET(self):
        """无参数；返回真实加载模型、计算设备和忙闲状态。"""
        owner = self.server.owner
        if self.path == "/health":
            self.send_json(200, {"ok": True, "model": owner.name, "device": "cpu",
                                 "computeType": "int8", "busy": owner.lock.locked()})
        else:
            self.send_json(404, {"ok": False})

    def do_POST(self):
        """无参数；校验multipart录音，在推理锁内使用原Whisper small识别。"""
        if self.headers.get("Origin") or self.path != "/v1/audio/transcriptions":
            self.send_json(403, {"ok": False})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size < 2 * 1024 * 1024:
                raise ValueError("录音大小无效")
            raw = self.rfile.read(size)
            header = ("Content-Type: " + self.headers.get("Content-Type", "") + "\r\n\r\n").encode()
            message = BytesParser(policy=default).parsebytes(header + raw)
            audio = next(part.get_payload(decode=True) for part in message.iter_parts()
                         if part.get_param("name", header="content-disposition") == "file")
            if not audio or len(audio) > 1024 * 1024:
                raise ValueError("录音字段无效")
            owner = self.server.owner
            with owner.lock:
                segments, info = owner.model.transcribe(io.BytesIO(audio), language="zh",
                    vad_filter=True, beam_size=5, initial_prompt="欣爱。")
                text = "".join(segment.text for segment in segments).strip()
            self.send_json(200, {"text": text, "language": info.language,
                                 "asrDeviceId": owner.device, "model": owner.name})
        except Exception:
            self.send_json(400, {"ok": False, "error": "端侧识别失败"})

    def send_json(self, status, value):
        """status/value为HTTP状态和脱敏响应；禁止缓存识别内容。"""
        raw = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def setup(self):
        """无参数；限制本地请求读取时间，避免慢连接占用线程。"""
        super().setup()
        self.connection.settimeout(180)

    def log_message(self, *_args):
        """_args为默认访问日志；不写入语音内容。"""
        return
