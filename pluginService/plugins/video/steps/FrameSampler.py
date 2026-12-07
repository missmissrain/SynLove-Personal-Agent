"""功能：均匀抽取视频帧；参数out_dir为帧目录，frame_width默认640。
实现：单类步骤由视频流水线装配，不独立启动服务。
"""
import os
from pathlib import Path
from kernel.process.ProcessManager import ProcessManager
FFMPEG = os.environ.get("FFMPEG") or "ffmpeg"


class FrameSampler:
    """按时间均匀抽帧（默认 20 帧）。"""

    def __init__(self, out_dir, frame_width=640):
        """out_dir：帧目录；frame_width：缩放宽度。"""
        self.out_dir = Path(out_dir)
        self.width = int(frame_width)

    def _duration(self, video_path):
        """video_path为输入视频；通过受管ffprobe获取秒数，无法解析时返回0。"""
        result = ProcessManager(Path.cwd()).run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(video_path)],
            timeout=15,
        )
        try:
            return float(result.stdout.strip())
        except ValueError:
            return 0.0

    def sample(self, video_path, count=20):
        """video_path为视频，count为目标帧数；返回成功抽取的(时间秒,图片路径)列表。"""
        self.out_dir.mkdir(parents=True, exist_ok=True)
        duration = self._duration(video_path)
        if duration <= 0:
            raise RuntimeError("取不到视频时长（ffprobe 失败）")
        count = max(1, int(count))
        step = duration / (count + 1)
        frames = []
        for index in range(count):
            moment = round(step * (index + 1), 2)
            target = self.out_dir / f"frame-{index + 1:03d}.jpg"
            result = ProcessManager(Path.cwd()).run(
                [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-ss", str(moment),
                 "-i", str(video_path), "-frames:v", "1", "-vf", f"scale={self.width}:-2", str(target)],
                timeout=120,
            )
            if result.returncode == 0 and target.is_file():
                frames.append((moment, str(target)))
        print(f"[抽帧] 时长 {duration:.1f}s，取到 {len(frames)} 帧", flush=True)
        return frames
