"""端侧语音识别服务：本机CPU加载原规格Whisper small，经SSH回环转发供已登记手机调用。

注册参数model默认为small，host固定回环，port默认18881；只读本地权重，不自动降级模型。
默认中文、INT8、单请求串行，不在日志记录语音内容。
"""
import threading
from kernel.transport.BoundedHttpServer import BoundedHttpServer
from kernel.terminal.runtime.client.LocalAsrHandler import LocalAsrHandler


class LocalAsrServer:
    """在终端内运行原有ASR规格，服务器只通过加密隧道请求。"""

    def __init__(self, model="small", port=18881, device_id="tianxuan"):
        """model为原模型名，默认small；port为回环端口；device_id为承载识别的终端标识。"""
        from faster_whisper import WhisperModel
        self.lock = threading.Lock()
        self.name = model
        self.device = device_id
        self.model = WhisperModel(model, device="cpu", compute_type="int8",
                                  local_files_only=True, cpu_threads=4)
        self.server = BoundedHttpServer(("127.0.0.1", port), LocalAsrHandler)
        self.server.owner = self

    def serve_forever(self):
        """无参数；启动端侧服务，模型已预加载，不在每次唤醒时重新加载。"""
        self.server.serve_forever()
