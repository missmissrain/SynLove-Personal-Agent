"""功能：经统一模型接口转写音频并恢复分块时间；参数config为语言和VAD配置。
实现：单类步骤由视频流水线装配，不独立启动服务。
"""
import time
from pathlib import Path
from services.ModelHub import ModelHub
from kernel.transport.ServiceClient import MAX_AUDIO


class SpeechRecognizer:
    """调用 whisper 服务做转写。"""

    def __init__(self, config):
        """config：whisper 段。"""
        self.vad_filter = bool(config.get("vadFilter", True))
        self.models = ModelHub()
        self.service = self.models.service("asr")
        self.client = self.models.client("asr")
        self.language = config.get("language", "zh")
        self.idle = int(config.get("idleSeconds", 120))

    def _ensure(self):
        """按统一 ModelHub 入口准备 ASR；远程服务不在业务层自行启动进程。"""
        self.models.ensure_service("asr", self.idle)

    def transcribe(self, wav_path):
        """wav_path为待转写音频；返回text、segments和language，超限时分块并恢复时间。"""
        self._ensure()
        started = time.time()
        if Path(wav_path).stat().st_size > MAX_AUDIO:
            return self._transcribe_chunks(wav_path)
        data = self.client.transcribe(wav_path, self.language, self.vad_filter)
        # 音乐/演唱会这类视频 VAD 会把歌声滤掉：没转出字就关掉 VAD 再试一次
        if not str(data.get("text", "")).strip() and self.vad_filter and self.service.get("dialect") == "whisper":
            print("[ASR] 首次为空，关闭 VAD 重试…", flush=True)
            data = self.client.transcribe(wav_path, self.language, False)
        print(f"[ASR] {len(data.get('text', ''))} 字，{len(data.get('segments', []))} 段，"
              f"用时 {time.time() - started:.1f}s", flush=True)
        return data

    def _transcribe_chunks(self, wav_path):
        """wav_path 为超限 PCM WAV；按字节上限分块上传并还原分段时间偏移。"""
        import tempfile
        import wave
        result = {"text": "", "segments": [], "language": self.language}
        with wave.open(str(wav_path), "rb") as source, tempfile.TemporaryDirectory() as directory:
            params = source.getparams()
            frame_size = params.nchannels * params.sampwidth
            frames = (MAX_AUDIO - 4096) // frame_size
            offset = 0
            while True:
                data = source.readframes(frames)
                if not data:
                    break
                path = Path(directory) / "chunk.wav"
                with wave.open(str(path), "wb") as target:
                    target.setparams(params)
                    target.writeframes(data)
                part = self.client.transcribe(path, self.language, self.vad_filter)
                result["text"] += part["text"]
                for segment in part.get("segments", []):
                    result["segments"].append({**segment, "start": segment["start"] + offset,
                                               "end": segment["end"] + offset})
                offset += len(data) / frame_size / params.framerate
                print(f"[ASR] 分块上传已完成 {offset:.1f}s", flush=True)
        return result
