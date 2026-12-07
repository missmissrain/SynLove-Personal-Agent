"""功能：视频插件统一入口，负责参数校验并调用视频分析流水线。
实现：公共入口提交至视频服务做输入授权与产物发布，隔离 Worker 执行所属流水线。
注册参数：root为源码根，pipeline可注入；SYNLOVE_VIDEO_CONFIG/DATA_ROOT绑定所属配置和数据根，默认本项目。
"""
import json
import os
from pathlib import Path

class Plugin:
    """视频分析能力的插件入口。"""

    def __init__(self, root=None, pipeline=None):
        """root 为项目根；pipeline 为可选的隔离测试流水线。"""
        self.root = Path(root) if root else Path(__file__).resolve().parents[3]
        self.pipeline = pipeline

    def capabilities(self):
        """无参数；返回视频插件能力名。"""
        return ["video"]

    def handle(self, action, payload):
        """action 必须为 digest；payload 含 pathOrUrl、frames、language。"""
        if action != "digest":
            raise ValueError("未知视频动作：" + str(action))
        target = str((payload or {}).get("pathOrUrl") or "").strip()
        if not target:
            raise ValueError("pathOrUrl 不能为空")
        if os.environ.get("SYNLOVE_SERVICE_WORKER") != "1":
            if not target.startswith(("artifact:", "http://", "https://")):
                raise ValueError("视频文件必须先上传为 artifact")
            from microServices.ServiceManager import ServiceManager
            from kernel.transport.ServiceTransport import ServiceTransport
            manager = ServiceManager(self.root)
            manager.ensure_service("video")
            response = ServiceTransport(manager.registry.get_service("video")).call({
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "video_digest", "arguments": {**payload, "pathOrUrl": target}}})
            if "error" in response:
                raise RuntimeError(response["error"]["message"])
            return response["result"]
        config = Path(os.environ.get("SYNLOVE_VIDEO_CONFIG") or
                      Path(__file__).parent / "config" / "videoDigest.json")
        from pluginService.plugins.video.steps.videoDownloader import loginRequired
        if self.pipeline is None:
            from pluginService.plugins.video.pipeline.videoPipeline import videoPipeline
            data_root = Path(os.environ.get("SYNLOVE_VIDEO_DATA_ROOT") or self.root)
            self.pipeline = videoPipeline(json.loads(config.read_text(encoding="utf-8-sig")), data_root)
        try:
            report, summary = self.pipeline.run(target, frames=payload.get("frames"), language=payload.get("language"))
        except loginRequired as error:
            raise RuntimeError(f"服务端站点需要登录：{error}。请配置登录凭据后重试。") from error
        report_path = Path(report).resolve()
        allowed = Path(self.pipeline.report_dir).resolve()
        if not report_path.is_relative_to(allowed) or not report_path.is_file():
            raise RuntimeError("视频报表不存在或不在服务输出目录内")
        return {"content": [{"type": "text", "text": summary}], "reportPath": str(report_path)}
