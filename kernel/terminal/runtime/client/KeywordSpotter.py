"""功能：提供端侧关键词监测接口，优先调用可配置的轻量模型，不调用完整ASR。

注册参数 wake_word 默认“欣爱”；model_path 为 KWS 模型目录或旧版 metadata.json；
threshold 默认 0.5；cooldown_seconds 默认 1.5；本类只输出命中事件和分数，不保存原始音频。
支持两种后端：
- sherpa-onnx：model_path 指向包含 tokens.txt、encoder/decoder/joiner、keywords.txt 的目录；
- 注入 detector：测试或平台热词 API 使用。
"""

import json
import os
import time
from collections import deque


class KeywordSpotter:
    """端侧 KWS 适配器，sherpa-onnx 模型与平台热词 API 均可替换。"""

    def __init__(self, wake_word="欣爱", model_path="", threshold=0.5,
                 sample_rate=16000, window_seconds=1.0, cooldown_seconds=1.5,
                 detector=None, cnn_model="", cnn_meta="",
                 chunk_seconds=2.0, chunk_hop_seconds=0.1):
        """wake_word 为关键词；model_path 为模型目录或 metadata.json；
        detector 为平台或测试注入的检测函数。"""
        self.wake_word = str(wake_word)
        self.model_path = str(model_path or "")
        self.threshold = float(threshold)
        self.sample_rate = int(sample_rate)
        self.window_bytes = int(self.sample_rate * float(window_seconds) * 2)
        self.cooldown_seconds = float(cooldown_seconds)
        self.detector = detector
        self.buffer = deque(maxlen=max(1, self.window_bytes))
        self.last_hit = 0.0
        self.backend = "injected" if detector else "unconfigured"
        self.metadata = {}
        self.spotter = None
        self.stream = None
        self.last_result = ""
        self.cnn = None
        self.chunk_seconds = float(chunk_seconds)
        self.chunk_hop_seconds = float(chunk_hop_seconds)
        self.pcm = bytearray()
        self.pcm_since = 0
        self.chunk_window = int(self.sample_rate * self.chunk_seconds) * 2
        self.chunk_hop = int(self.sample_rate * self.chunk_hop_seconds) * 2
        if self.model_path:
            if os.path.isdir(self.model_path):
                self._load_sherpa()
            else:
                self._load_metadata()
        if cnn_model and cnn_meta:
            try:
                from kernel.terminal.runtime.client.CnnWakeWord import CnnWakeWord
                self.cnn = CnnWakeWord(cnn_model, cnn_meta, threshold=threshold)
                if not self.cnn.available():
                    self.cnn = None
            except Exception:
                self.cnn = None
        if self.cnn is not None and self.spotter is not None:
            self.backend = "sherpa+cnn"
        elif self.cnn is not None:
            self.backend = "cnn"


    def available(self):
        """无参数；返回是否有可执行的端侧 KWS 后端。"""
        return (self.detector is not None or self.spotter is not None
                or self.cnn is not None or bool(self.model_path and self.metadata))

    def push_frame(self, frame):
        """frame 为 16-bit 单声道 PCM 字节；返回 hit、score 和 backend，不调用 ASR。"""
        if not frame:
            return {"hit": False, "score": 0.0, "backend": self.backend}
        self.buffer.extend(frame)
        if self.cnn is not None and self.cnn.available():
            signal = self.cnn.push_frame(frame)
            if signal.get("hit"):
                return signal
        if self.spotter is not None:
            return self._push_sherpa(frame)
        if self.detector is None:
            return {"hit": False, "score": 0.0, "backend": self.backend}
        score = float(self.detector(bytes(self.buffer), self.sample_rate, self.wake_word))
        return self._judge(score)

    def _judge(self, score):
        """score 为 0 到 1 的命中分数；返回带冷却判断的事件。"""
        now = time.monotonic()
        hit = score >= self.threshold and now - self.last_hit >= self.cooldown_seconds
        if hit:
            self.last_hit = now
        return {"hit": hit, "score": round(score, 4), "backend": self.backend}

    def _push_sherpa(self, frame):
        """frame 为 int16 PCM；按 2 秒窗口滑动解码，返回命中状态。

        实测长音频整段流式会漏检，改为每次用独立流解码最近 2 秒，
        每 0.5 秒滑动一次；窗口与步长可在配置里调整。
        """
        import numpy as np

        self.pcm.extend(frame)
        keep = self.chunk_window + self.chunk_hop
        if len(self.pcm) > keep * 2:
            del self.pcm[:len(self.pcm) - keep]
        self.pcm_since += len(frame)
        if len(self.pcm) < self.chunk_window or self.pcm_since < self.chunk_hop:
            return {"hit": False, "score": 0.0, "backend": self.backend}
        self.pcm_since = 0
        chunk = bytes(self.pcm[-self.chunk_window:])
        # 静音窗口不跑模型，降低常驻 CPU；说话时才按 0.1 秒步长解码。
        whole = np.frombuffer(chunk, dtype=np.int16).astype(np.float32)
        if whole.size and float(np.sqrt(np.mean(whole * whole))) < 60:
            return {"hit": False, "score": 0.0, "backend": self.backend}
        stream = self.spotter.create_stream()
        result = ""
        try:
            for index in range(0, len(chunk), 1280):
                part = np.frombuffer(chunk[index:index + 1280], dtype=np.int16)
                stream.accept_waveform(self.sample_rate,
                                       part.astype(np.float32) / 32768.0)
                while self.spotter.is_ready(stream):
                    self.spotter.decode_stream(stream)
                    # 命中只在当前解码步可见，继续解码可能清空该结果。
                    result = self.spotter.get_result(stream)
                    if result:
                        break
                if result:
                    break
        finally:
            try:
                stream.release()
            except Exception:
                pass
        if not result:
            return {"hit": False, "score": 0.0, "backend": self.backend}
        self.last_result = str(result)
        self.pcm.clear()
        self.pcm_since = 0
        return self._judge(1.0)

    def reset(self):
        """无参数；清空环形缓冲区、识别流并重置冷却时间。"""
        self.buffer.clear()
        self.pcm.clear()
        self.pcm_since = 0
        self.last_hit = 0.0
        if self.cnn is not None:
            self.cnn.reset()
        if self.stream is not None:
            try:
                self.spotter.reset_stream(self.stream)
            except Exception:
                pass

    def status(self):
        """无参数；返回脱敏后端状态，供终端上报 kwsAvailable/kwsBackend。"""
        return {"available": self.available(), "backend": self.backend,
                "modelPath": self.model_path, "lastResult": self.last_result}

    def _load_sherpa(self):
        """无参数；从模型目录加载 sherpa-onnx 关键词检测器。"""
        try:
            import sherpa_onnx
        except Exception:
            self.backend = "unconfigured"
            return
        tokens = os.path.join(self.model_path, "tokens.txt")
        keywords = os.path.join(self.model_path, "keywords.txt")
        if not os.path.isfile(tokens) or not os.path.isfile(keywords):
            self.backend = "unavailable"
            return
        try:
            self.spotter = sherpa_onnx.KeywordSpotter(
                tokens=tokens,
                encoder=self._pick("encoder"),
                decoder=self._pick("decoder"),
                joiner=self._pick("joiner"),
                num_threads=1,
                max_active_paths=4,
                keywords_file=keywords,
                keywords_score=2.0,
                keywords_threshold=0.1,
                num_trailing_blanks=1,
                provider="cpu",
            )
            self.stream = self.spotter.create_stream()
            self.backend = "sherpa"
        except Exception:
            self.spotter = None
            self.stream = None
            self.backend = "unavailable"

    def _pick(self, prefix):
        """prefix 为 encoder/decoder/joiner；返回模型目录里对应的 onnx 文件。"""
        names = [name for name in os.listdir(self.model_path)
                 if name.startswith(prefix) and name.endswith(".onnx")]
        if not names:
            raise FileNotFoundError("KWS 模型缺少 %s*.onnx" % prefix)
        names.sort(key=lambda name: ("int8" not in name, name))
        return os.path.join(self.model_path, names[0])

    def _load_metadata(self):
        """无参数；读取模型旁的 metadata.json，仅用于能力登记，不加载完整ASR。"""
        try:
            with open(self.model_path, "r", encoding="utf-8") as handle:
                self.metadata = json.load(handle)
            self.backend = "model"
        except Exception:
            self.metadata = {}
            self.backend = "unavailable"
