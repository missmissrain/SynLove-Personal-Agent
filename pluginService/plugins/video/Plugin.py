"""功能：视频插件统一入口，负责参数校验并调用视频分析流水线。
实现：公共入口在插件服务内执行唯一视频流水线，输入授权与产物边界由插件自身负责。
注册参数：root为源码根，pipeline可注入；SYNLOVE_VIDEO_CONFIG/DATA_ROOT绑定所属配置和数据根，默认本项目。
"""
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from kernel.transport.HttpText import HttpText
from kernel.storage.ArtifactStore import ArtifactStore
from pluginService.plugins.video.report.ReportBundle import ReportBundle

class Plugin:
    """视频分析能力的插件入口。"""

    HOSTS = ("bilibili.com", "b23.tv", "douyin.com", "xiaohongshu.com", "xhslink.com",
             "youtube.com", "youtu.be", "weibo.com", "zhihu.com")

    def __init__(self, root=None, pipeline=None, config=None):
        """root 为项目根；pipeline 为隔离流水线；config 可注入所属附件存储。"""
        self.root = Path(root) if root else Path(__file__).resolve().parents[3]
        self.pipeline = pipeline
        self.config_path = (config or {}).get("businessConfigPath")
        self.work_dir = (config or {}).get("workDir")
        self.files = (config or {}).get("artifactStore") or ArtifactStore(
            self.root / "runtime" / "pluginService" / "files")

    def capabilities(self):
        """无参数；返回视频插件能力名。"""
        return ["video"]

    def handle(self, action, payload):
        """action 为 digest 或 download；payload 包含对应的媒体地址与处理参数。"""
        if action == "download":
            from pluginService.plugins.video.VideoDownload import VideoDownload
            values = payload or {}
            return VideoDownload(self.root, self.files).run(
                str(values.get("url") or ""), bool(values.get("audioOnly", False)),
                values.get("maxSeconds", 0))
        if action != "digest":
            raise ValueError("未知视频动作：" + str(action))
        target = str((payload or {}).get("pathOrUrl") or "").strip()
        if not target:
            raise ValueError("pathOrUrl 不能为空")
        if target.startswith("artifact:"):
            target = str(self.files.resolve(target[9:]))
            if not Path(target).is_file():
                raise ValueError("视频附件不存在")
        elif target.startswith(("http://", "https://")):
            host = urlsplit(target).hostname or ""
            if not any(host == name or host.endswith("." + name) for name in self.HOSTS):
                raise ValueError("视频域名未获准；可以先上传视频文件")
            HttpText().validate_url(target)
        else:
            raise ValueError("视频文件必须先上传为 artifact")
        configured = os.environ.get("SYNLOVE_VIDEO_CONFIG") or self.config_path
        config = Path(configured) if configured else Path(__file__).parent / "config" / "videoDigest.json"
        if configured and not config.is_absolute():
            config = self.root / config
        from pluginService.plugins.video.steps.videoDownloader import loginRequired
        if self.pipeline is None:
            from pluginService.plugins.video.pipeline.videoPipeline import videoPipeline
            data_root = Path(os.environ.get("SYNLOVE_VIDEO_DATA_ROOT") or self.root)
            self.pipeline = videoPipeline(json.loads(config.read_text(encoding="utf-8-sig")), data_root)
            if self.work_dir:
                work = (self.root / self.work_dir).resolve()
                if not work.is_relative_to(self.root.resolve()):
                    raise ValueError("视频工作目录不属于插件数据根")
                self.pipeline.media_dir = work / "media"
                self.pipeline.report_dir = work / "reports"
        try:
            report, summary = self.pipeline.run(target, frames=payload.get("frames"), language=payload.get("language"))
        except loginRequired as error:
            raise RuntimeError(f"服务端站点需要登录：{error}。请配置登录凭据后重试。") from error
        report_path = Path(report).resolve()
        allowed = Path(self.pipeline.report_dir).resolve()
        if not report_path.is_relative_to(allowed) or not report_path.is_file():
            raise RuntimeError("视频报表不存在或不在服务输出目录内")
        key = ReportBundle(allowed.parent).publish(report_path, self.files)
        return {"content": [{"type": "text", "text": summary},
                            {"type": "text", "text": "报表文件ID：" + key}],
                "artifacts": [{"id": key, "name": "report.zip"}]}
