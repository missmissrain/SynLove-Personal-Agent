"""CNN 唤醒词检测器。

功能：加载训练好的 ONNX 唤醒模型，对 16k 单声道 PCM 做滑动窗口推理。
注册参数 model_path 为 ONNX，meta_path 为训练元数据；threshold 缺省读 meta。
与训练端 LogMel 使用同一套梅尔参数，保证特征一致。
"""

import json
import time

import numpy as np


class CnnWakeWord:
    """小型 CNN 唤醒模型推理封装。"""

    def __init__(self, model_path, meta_path, threshold=None):
        """model_path/meta_path 为模型文件；threshold 为覆盖阈值。"""
        self.model_path = str(model_path or "")
        self.meta_path = str(meta_path or "")
        self.session = None
        self.available_flag = False
        self.backend = "cnn"
        self.buffer = np.zeros(0, dtype=np.int16)
        self.since_run = 0
        self.scores = []
        self.last_hit = 0.0
        self.meta = {}
        self.threshold = 0.9
        self.override = threshold
        self._load()

    def _load(self):
        """无参数；读取 meta 与 ONNX，失败时标记不可用。"""
        try:
            import onnxruntime as ort
        except Exception:
            return
        try:
            with open(self.meta_path, "r", encoding="utf-8") as handle:
                self.meta = json.load(handle)
        except Exception:
            self.meta = {}
        try:
            self.session = ort.InferenceSession(self.model_path,
                                                providers=["CPUExecutionProvider"])
        except Exception:
            self.session = None
            return
        self.sr = int(self.meta.get("sampleRate", 16000))
        self.n_mels = int(self.meta.get("nMels", 40))
        self.frames = int(self.meta.get("frames", 120))
        self.window = int(self.sr * float(self.meta.get("windowSeconds", 1.2)))
        self.hop = int(self.sr * float(self.meta.get("hopSeconds", 0.2)))
        self.threshold = float(self.meta.get("threshold", 0.9) if self.meta else 0.9)
        if self.override is not None:
            self.threshold = float(self.override)
        self.n_fft = 512
        self.win_length = 400
        self.hop_length = 160
        self.fmin = 40
        self.fmax = min(7600, self.sr // 2 - 100)
        self.mel_fb = self._filterbank()
        self.window_fn = np.hanning(self.win_length).astype(np.float32)
        self.available_flag = True

    def available(self):
        """无参数；返回模型与依赖是否就绪。"""
        return self.available_flag

    def reset(self):
        """无参数；清空缓冲与平滑分数。"""
        self.buffer = np.zeros(0, dtype=np.int16)
        self.since_run = 0
        self.scores = []

    def push_frame(self, pcm):
        """pcm 为 int16 单声道字节；返回 hit、score 与 backend。"""
        if not self.available_flag or not pcm:
            return {"hit": False, "score": 0.0, "backend": "cnn"}
        data = np.frombuffer(pcm, dtype=np.int16)
        self.buffer = np.concatenate([self.buffer, data])[-(self.window + self.hop * 3):]
        self.since_run += data.size
        if self.buffer.size < self.window or self.since_run < self.hop:
            return {"hit": False, "score": 0.0, "backend": "cnn"}
        self.since_run = 0
        feature = self._features(self.buffer[-self.window:])
        logits = self.session.run(None, {"mel": feature[None, None].astype(np.float32)})[0][0]
        exp = np.exp(logits - logits.max())
        score = float(exp[1] / exp.sum())
        self.scores.append(score)
        self.scores = self.scores[-2:]
        now = time.monotonic()
        hit = (len(self.scores) == 2 and min(self.scores) >= self.threshold
               and now - self.last_hit >= 1.5)
        if hit:
            self.last_hit = now
            self.reset()
        return {"hit": hit, "score": round(score, 4), "backend": "cnn"}

    def _filterbank(self):
        """无参数；构造与训练一致的三角梅尔滤波器。"""
        def hz_to_mel(hz):
            return 2595.0 * np.log10(1.0 + np.asarray(hz, dtype=np.float64) / 700.0)

        def mel_to_hz(mel):
            return 700.0 * (10.0 ** (np.asarray(mel, dtype=np.float64) / 2595.0) - 1.0)

        bins = self.n_fft // 2 + 1
        edges = mel_to_hz(np.linspace(hz_to_mel(self.fmin), hz_to_mel(self.fmax),
                                      self.n_mels + 2))
        freqs = np.linspace(0, self.sr / 2, bins)
        fb = np.zeros((self.n_mels, bins), dtype=np.float32)
        for index in range(self.n_mels):
            left, center, right = edges[index], edges[index + 1], edges[index + 2]
            rising = (freqs - left) / max(1e-6, center - left)
            falling = (right - freqs) / max(1e-6, right - center)
            fb[index] = np.maximum(0.0, np.minimum(rising, falling))
        return fb

    def _features(self, samples):
        """samples 为 int16 窗口；返回 (n_mels, frames) float32。"""
        data = samples.astype(np.float32) / 32768.0
        peak = float(np.max(np.abs(data))) if data.size else 0.0
        if peak > 0:
            data = data / peak * 0.9
        need = (self.frames - 1) * self.hop_length + self.win_length
        if data.size < need:
            data = np.pad(data, (0, need - data.size))
        data = data[:need]
        view = np.lib.stride_tricks.sliding_window_view(data, self.win_length)[::self.hop_length]
        view = view[:self.frames]
        spectrum = np.fft.rfft(view * self.window_fn, n=self.n_fft)
        power = (np.abs(spectrum) ** 2).astype(np.float32)
        mel = power @ self.mel_fb.T
        logmel = np.log(mel + 1e-6)
        mean = float(np.mean(logmel))
        std = float(np.std(logmel))
        if std > 1e-5:
            logmel = (logmel - mean) / std
        return logmel.T.astype(np.float32)
