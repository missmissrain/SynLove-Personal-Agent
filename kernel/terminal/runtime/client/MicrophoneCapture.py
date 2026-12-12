"""功能：在已授权的终端上采集短时麦克风片段，供本地唤醒检测和端侧ASR使用。

注册参数sample_rate默认16000、channels默认1、block_seconds默认0.2；
本类只在上层显式启动后打开麦克风，不上传原始音频，也不保存长期录音。
"""
import queue
import threading


class MicrophoneCapture:
    """将sounddevice输入流封装成有界PCM帧队列，避免阻塞终端心跳。"""

    def __init__(self, sample_rate=16000, channels=1, block_seconds=0.2):
        """sample_rate为采样率；channels为声道数；block_seconds为单帧时长。"""
        self.sample_rate = int(sample_rate)
        self.channels = int(channels)
        self.block_size = max(1, int(self.sample_rate * float(block_seconds)))
        self.frames = queue.Queue(maxsize=32)
        self.stream = None
        self.lock = threading.RLock()

    def available(self):
        """无参数；检查端侧依赖和输入设备，不打开麦克风。"""
        try:
            import sounddevice as sd
            sd.query_devices(kind="input")
            return True
        except Exception:
            return False

    def start(self):
        """无参数；打开输入流并开始投递有界PCM帧。"""
        import sounddevice as sd
        with self.lock:
            if self.stream is not None:
                return {"ok": True, "state": "running"}
            self.stream = sd.RawInputStream(
                samplerate=self.sample_rate, channels=self.channels,
                dtype="int16", blocksize=self.block_size,
                callback=self._on_audio)
            self.stream.start()
            return {"ok": True, "state": "running"}

    def stop(self):
        """无参数；停止并释放输入流，同时丢弃残留帧。"""
        with self.lock:
            stream, self.stream = self.stream, None
            if stream is not None:
                stream.stop()
                stream.close()
            while True:
                try:
                    self.frames.get_nowait()
                except queue.Empty:
                    break
        return {"ok": True, "state": "stopped"}

    def read(self, timeout=1.0):
        """timeout为等待秒数；返回一帧PCM字节，超时返回空字节。"""
        try:
            return bytes(self.frames.get(timeout=float(timeout)))
        except queue.Empty:
            return b""

    def _on_audio(self, data, frames, timing, status):
        """data为sounddevice回调PCM；只放入有界队列，不执行模型或网络请求。"""
        if status:
            return
        try:
            self.frames.put_nowait(bytes(data))
        except queue.Full:
            try:
                self.frames.get_nowait()
                self.frames.put_nowait(bytes(data))
            except queue.Empty:
                pass
