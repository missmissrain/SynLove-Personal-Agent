"""功能：实现KWS待命、唤醒后录音和ASR提交。

注册参数capture为MicrophoneCapture、spotter为KeywordSpotter；
待命阶段只运行端侧关键词监测，不调用完整ASR；命中后保留环形预录音，
并通过on_wake_started通知上层预热ASR，再在句尾提交完整音频。
"""
import io
import json
import math
import struct
import threading
import time
import wave
from collections import deque
from kernel.terminal.runtime.client.MicrophoneCapture import MicrophoneCapture
from kernel.terminal.runtime.client.KeywordSpotter import KeywordSpotter
from kernel.terminal.runtime.client.SystemAudioPause import SystemAudioPause
from kernel.transport.HttpJson import JsonHttpClient


class ListeningStandby:
    """把“被选中设备”和“真正打开麦克风”分开，持续待命直到服务器明确停止。"""

    def __init__(self, capture=None, asr_url="",
                 lease_seconds=0, wake_word="欣爱", on_wake=None,
                 on_wake_started=None, spotter=None, pre_roll_seconds=1.2,
                 silence_seconds=0.6, kws_model_path="", kws_threshold=0.5,
                 kws_cooldown_seconds=1.5, pause_system_audio=True,
                 audio_pauser=None, asr_streaming_url="", asr_gateway_url="", kws_fallback_asr=True,
                 fallback_rms=180, fallback_onset_seconds=0.3,
                 verify_wake=False,
                 cnn_model="", cnn_meta=""):
        """capture为采音器；asr_url为本机ASR地址；on_wake接收句尾音频；
        on_wake_started在KWS命中时触发；pre_roll_seconds为环形预录秒数。"""
        self.capture = capture or MicrophoneCapture(block_seconds=0.02)
        self.asr_url = str(asr_url or "").strip()
        self.asr_client = JsonHttpClient(base="", timeout=20, limit=2 * 1024 * 1024)
        self.streaming_url = str(asr_streaming_url or "").strip()
        self.asr_gateway_url = str(asr_gateway_url or "").strip()
        self.asr_backend = "unknown"
        # KWS 在部分真实人声上会漏检；语音段仍交给一次 ASR 复核，避免叫了没反应。
        self.fallback_asr = bool(kws_fallback_asr)
        self.verify_wake = bool(verify_wake)
        self.fallback_rms = float(fallback_rms)
        self.fallback_frames = max(1, int(float(fallback_onset_seconds) / 0.05))

        self.lease_seconds = int(lease_seconds)
        self.wake_word = wake_word
        self.on_wake = on_wake
        self.on_wake_started = on_wake_started
        self.spotter = spotter or KeywordSpotter(
            wake_word=wake_word, model_path=kws_model_path,
            threshold=kws_threshold, cooldown_seconds=kws_cooldown_seconds,
            cnn_model=cnn_model, cnn_meta=cnn_meta)
        self.audio_pauser = audio_pauser or SystemAudioPause(pause_system_audio)
        self.audio_pause_result = {"ok": True, "state": "not_started"}
        self.pre_roll_seconds = float(pre_roll_seconds)
        self.silence_frames = max(1, int(float(silence_seconds) / 0.02))
        self.stop_event = threading.Event()
        self.thread = None
        self.expires_at = 0
        self.asr_ready = False
        self.lock = threading.RLock()

    def start(self, expires_at=None):
        """expires_at仅为旧配置兼容参数；长期待命不读取命令到期时间。"""
        if not self.capture.available():
            return {"ok": False, "state": "captureUnavailable", "error": "没有可用麦克风或采音依赖"}
        with self.lock:
            # 兼容旧调用方，但不再把服务器命令有效期当作麦克风租约。
            self.expires_at = 0
            self.stop_event.clear()
            self.asr_ready = self._warm_asr()
            self.audio_pause_result = self.audio_pauser.pause()
            try:
                self.capture.start()
            except Exception:
                self.audio_pause_result = self.audio_pauser.resume()
                raise
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, daemon=True, name="SynLoveListening")
                self.thread.start()
        return {"ok": True, "state": "armed", "expiresAt": self.expires_at,
                "asrReady": self.asr_ready}

    def stop(self):
        """无参数；停止采音并尝试恢复系统音频，返回恢复失败回执供调用方重试。"""
        with self.lock:
            self.stop_event.set()
            try:
                self.capture.stop()
            finally:
                audio_result = self.audio_pause_result = self.audio_pauser.resume()
        if not audio_result["ok"]:
            return {"ok": False, "state": "stopped", "systemAudio": audio_result}
        return {"ok": True, "state": "stopped"}

    def status(self):
        """无参数；返回脱敏待命状态，不返回录音内容。"""
        return {"state": "armed" if self.thread and self.thread.is_alive() else "stopped",
                "expiresAt": self.expires_at, "asrReady": self.asr_ready,
                "kwsAvailable": self.spotter.available(),
                "kwsBackend": getattr(self.spotter, "backend", "unknown"),
                "asrBackend": self.asr_backend,
                "fallbackAsr": self.fallback_asr,
                "systemAudio": self.audio_pauser.status()}

    def _run(self):
        """无参数；执行监听循环并确保线程异常退出时恢复系统音频。"""
        try:
            self._run_loop()
        finally:
            self.audio_pause_result = self.audio_pauser.resume()

    def _run_loop(self):
        """无参数；待命只跑KWS，命中后录制并在句尾调用一次ASR。"""
        active = []
        silent = 0
        recording = False
        voice_frames = 0
        fallback = False
        pre_roll_bytes = 0
        pre_roll = deque(maxlen=max(1, int(self.pre_roll_seconds / 0.02)))
        while not self.stop_event.is_set():
            frame = self.capture.read(0.05)
            if not frame:
                continue
            if not recording:
                pre_roll.append(frame)
                signal = self.spotter.push_frame(frame)
                hit = bool(signal.get("hit"))
                if not hit and self.fallback_asr:
                    # 只在有持续语音能量时才启动回退，不做连续 ASR。
                    voice_frames = voice_frames + 1 if self._rms(frame) >= self.fallback_rms else 0
                    if voice_frames >= self.fallback_frames:
                        hit = True
                        signal = {"score": 0.0, "backend": "fallback"}
                if hit:
                    fallback = signal.get("backend") == "fallback"
                    if fallback:
                        self.spotter.reset()
                    recording = True
                    active = list(pre_roll)
                    pre_roll_bytes = sum(map(len, active))
                    silent = 0
                    voice_frames = 0
                    if self.on_wake_started and not fallback:
                        self.on_wake_started({
                            "wakeWord": self.wake_word,
                            "score": signal.get("score", 0),
                            "backend": signal.get("backend"),
                        })
                continue
            loud = self._rms(frame) > 500
            if loud:
                active.append(frame)
                silent = 0
            elif active:
                silent += 1
                active.append(frame)
                if silent >= self.silence_frames:
                    self._recognize(b"".join(active), fallback, pre_roll_bytes)
                    active, silent, recording = [], 0, False
                    pre_roll.clear()
                    self.spotter.reset()
            if len(active) > 500:
                self._recognize(b"".join(active), fallback, pre_roll_bytes)
                active, silent, recording = [], 0, False
                pre_roll.clear()
                self.spotter.reset()
        self.capture.stop()

    def _warm_asr(self):
        """无参数；优先探测流式 ASR，失败时退回本机 ASR 健康检查。"""
        if self.streaming_url:
            try:
                import websocket
                ws = websocket.create_connection(self.streaming_url, timeout=3)
                ws.close()
                self.asr_backend = "streaming"
                return True
            except Exception:
                pass
        try:
            if not self.asr_url:
                return False
            self.asr_client.request_bytes("GET", self.asr_url.rsplit("/", 2)[0] + "/health",
                                          timeout=2, limit=32 * 1024)
            return True
        except Exception:
            return False

    def _recognize(self, raw, fallback, pre_roll_bytes):
        """raw 为短时 PCM，fallback 表示能量触发，pre_roll_bytes 为命中前缓冲字节数。"""
        audio = io.BytesIO()
        with wave.open(audio, "wb") as writer:
            writer.setnchannels(1)
            writer.setsampwidth(2)
            writer.setframerate(16000)
            writer.writeframes(raw)
        if not self.verify_wake and not fallback:
            # KWS 已判定唤醒：去掉唤醒词预录段，直接交给流式 ASR 出命令文本。
            trimmed = raw[pre_roll_bytes:]
            if len(trimmed) < 6400:
                trimmed = raw[-6400:]
            out = io.BytesIO()
            with wave.open(out, "wb") as writer:
                writer.setnchannels(1)
                writer.setsampwidth(2)
                writer.setframerate(16000)
                writer.writeframes(trimmed)
            if self.on_wake:
                self.on_wake({"text": "", "command": "", "wake": True,
                              "audio": out.getvalue()})
            return
        text = self._transcribe_audio(raw, audio.getvalue())
        if text is None:
            return
        if self.wake_word in text:
            command = text.split(self.wake_word, 1)[1]
        elif fallback and self.wake_word == "欣爱" and text.startswith(("欣愛", "心愛", "心爱")):
            # Whisper 可能把句首称呼转成繁体或同音字。仅在默认称呼的能量回退中接受。
            command = text[2:]
        else:
            return
        command = command.lstrip(" ，,、。.!！?？:：")
        if fallback and self.on_wake_started:
            self.on_wake_started({"wakeWord": self.wake_word, "score": 0.0, "backend": "fallback"})
        if self.on_wake:
            self.on_wake({"text": text, "command": command, "wake": True,
                          "audio": audio.getvalue()})

    def _transcribe_audio(self, raw, wav_bytes):
        """raw 为 16k 单声道 PCM；wav_bytes 为完整 WAV；返回文本，失败返回 None。"""
        if self.streaming_url or self.asr_gateway_url:
            try:
                from kernel.terminal.runtime.client.StreamingAsrClient import StreamingAsrClient
                if self.asr_gateway_url:
                    client = StreamingAsrClient.open_via(self.asr_gateway_url,
                                                        fallback_url=self.streaming_url)
                else:
                    client = StreamingAsrClient(self.streaming_url, timeout_seconds=30)
                if client.available():
                    step = 19200  # 600ms @16k mono s16le
                    frames = (raw[i:i + step] for i in range(0, len(raw), step))
                    result = client.transcribe(frames, sample_rate=16000)
                    text = str(result.get("text") or "").strip()
                    if text:
                        self.asr_backend = "streaming"
                        return text
            except Exception:
                pass
        if not self.asr_url:
            return None
        try:
            raw = self.asr_client.request_bytes("POST", self.asr_url,
                                                body=self._multipart(wav_bytes), timeout=20,
                                                limit=2 * 1024 * 1024,
                                                headers={"Content-Type": self._content_type})
            text = json.loads(raw.decode("utf-8")).get("text", "").strip()
        except Exception:
            return None
        self.asr_backend = "whisper"
        return text

    @property
    def _content_type(self):
        """无参数；生成本次multipart请求的固定边界类型。"""
        return "multipart/form-data; boundary=----SynLoveAudio"

    def _multipart(self, raw):
        """raw为WAV字节；组装仅供本机ASR使用的multipart请求。"""
        boundary = b"------SynLoveAudio"
        body = (boundary + b"\r\nContent-Disposition: form-data; name=\"file\"; filename=\"wake.wav\"\r\n"
                b"Content-Type: audio/wav\r\n\r\n" + raw + b"\r\n" + boundary + b"--\r\n")
        return body

    def _rms(self, raw):
        """raw为16位PCM；返回均方根音量，用于低成本本地VAD。"""
        if len(raw) < 2:
            return 0
        values = struct.unpack("<%dh" % (len(raw) // 2), raw[:len(raw) // 2 * 2])
        return math.sqrt(sum(value * value for value in values) / len(values))
