"""功能：视频插件的纯下载与音频提取能力。
实现：在插件数据根的临时目录运行 yt-dlp，结果经所属附件仓储发布，不暴露任意服务器路径。
注册参数：root 为视频插件数据根，files 为插件服务附件仓储；maxSeconds 默认 0 表示不截取。
"""

import tempfile
from pathlib import Path

from kernel.transport.HttpText import HttpText


class VideoDownload:
    """在视频插件内承接原命令行下载行为。"""

    def __init__(self, root, files):
        """root 为插件数据根，files 为受控附件存储；不启动额外 HTTP 服务。"""
        self.root = Path(root).resolve()
        self.files = files

    def run(self, url, audio_only=False, max_seconds=0):
        """url 为公开媒体地址，audio_only 控制 MP3 转码，max_seconds 为可选截取秒数；返回附件清单。"""
        import yt_dlp

        limit = int(max_seconds)
        if limit < 0 or limit > 86400:
            raise ValueError("maxSeconds 必须在 0 到 86400 之间")
        parent = self.root / "runtime" / "pluginService" / "videoDownloads"
        parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="download-", dir=parent) as folder:
            output = Path(folder)
            options = {
                "outtmpl": str(output / "%(title).120s-%(id)s.%(ext)s"),
                "noplaylist": True,
                "quiet": True,
                "no_warnings": True,
                "restrictfilenames": True,
                "windowsfilenames": True,
                "socket_timeout": 30,
                "retries": 1,
            }
            if audio_only:
                options["format"] = "bestaudio/best"
                options["postprocessors"] = [{"key": "FFmpegExtractAudio",
                                               "preferredcodec": "mp3", "preferredquality": "192"}]
            else:
                options["format"] = "bv*+ba/b"
                options["merge_output_format"] = "mp4"
            if limit:
                options["download_ranges"] = yt_dlp.utils.download_range_func(None, [(0, limit)])
            self.extract(url, options)
            paths = sorted(path for path in output.iterdir() if path.is_file() and not path.is_symlink()
                           and path.suffix.lower() in (".mp4", ".mkv", ".webm", ".mp3", ".m4a", ".opus"))
            if not paths:
                raise RuntimeError("下载完成但未找到媒体文件")
            return {"files": [{"id": self.files.publish(path, output), "name": path.name}
                              for path in paths]}

    @staticmethod
    def extract(url, options):
        """url 为公开媒体地址，options 为所属业务的 yt-dlp 参数；统一校验并执行提取。"""
        import yt_dlp

        HttpText().validate_url(url)
        with yt_dlp.YoutubeDL(options) as loader:
            info = loader.extract_info(url, download=True)
            if not info:
                raise RuntimeError("下载未返回媒体信息")
            return loader.prepare_filename(info)
