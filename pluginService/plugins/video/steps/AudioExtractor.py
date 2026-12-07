"""功能：抽取视频音轨为16kHz单声道WAV；参数out_dir为中间文件目录。
实现：单类步骤由视频流水线装配，不独立启动服务。
"""
import os
import time
from pathlib import Path
from kernel.process.ProcessManager import ProcessManager
FFMPEG = os.environ.get("FFMPEG") or "ffmpeg"


class AudioExtractor:
    """从视频里抽一条适合 ASR 的 wav。"""

    def __init__(self, out_dir):
        """out_dir：中间文件目录。"""
        self.out_dir = Path(out_dir)

    def extract(self, video_path):
        """video_path为输入视频；返回16k单声道WAV路径，进程失败或超时明确抛错。"""
        self.out_dir.mkdir(parents=True, exist_ok=True)
        wav_path = self.out_dir / (Path(video_path).stem + ".asr.wav")
        started = time.time()
        result = ProcessManager(Path.cwd()).run(
            [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", str(video_path),
             "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav_path)],
            timeout=120,
        )
        if result.returncode != 0 or not wav_path.is_file():
            raise RuntimeError("抽音频失败：" + (result.stderr or b'').decode('utf-8', 'replace')[:200])
        print(f"[音频] 已抽取 {wav_path.name}（{time.time() - started:.1f}s）", flush=True)
        return str(wav_path)
