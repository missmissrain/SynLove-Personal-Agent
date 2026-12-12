"""终端产物服务的管理动作。

功能：在终端服务内执行编码源码包上传和已签名结果读取；调用者只传路径与摘要。
注册参数：root 为项目根；local_root 为服务器本机终端运行目录；
默认只接受 runtime/codexDispatch 或 runtime/kugou-downloads 下的上传源。
"""

import base64
from pathlib import Path, PurePosixPath, PureWindowsPath

from terminalService.TerminalArtifacts import TerminalArtifacts
from terminalService.TerminalTransferProbe import TerminalTransferProbe


class TerminalArtifactHandler:
    """终端文件编排的 HTTP 应用层，拒绝任意本机上传源。"""

    def __init__(self, root, local_root=None):
        """root 为项目根；local_root 为本机终端作业目录，默认使用维护作业目录。"""
        self.root = Path(root).resolve()
        self.inbox = (self.root / "runtime/codexDispatch").resolve()
        self.music = (self.root / "runtime/kugou-downloads").resolve()
        self.local_root = Path(local_root or self.root / "runtime/maintenanceExecutor").resolve()
        self.artifacts = TerminalArtifacts(self.root)

    def handle(self, body):
        """body 为 upload/read 动作及固定字段；返回 JSON 可编码结果。"""
        if not isinstance(body, dict):
            raise ValueError("产物请求必须是对象")
        action = body.get("action")
        device = body.get("device")
        if device is not None and (not isinstance(device, str) or not device):
            raise ValueError("设备标识无效")
        if action == "probe":
            return TerminalTransferProbe(self.root).run(device)
        if action == "upload":
            if not isinstance(body.get("source"), str) or not isinstance(body.get("target"), str):
                raise ValueError("上传路径无效")
            source = Path(body["source"]).resolve(strict=True)
            if not source.is_file() or not any(source.is_relative_to(folder)
                                               for folder in (self.inbox, self.music)):
                raise ValueError("上传源不属于已登记产物目录")
            target = body["target"]
            if not (PurePosixPath(target).is_absolute() or PureWindowsPath(target).is_absolute()) \
                    or device in (None, "server"):
                raise ValueError("远端目标与设备无效")
            self.artifacts.upload_file(device, source, target)
            return {"ok": True}
        if action == "read":
            path, size, digest = body.get("path"), body.get("size"), body.get("sha256")
            if not isinstance(path, str) or not (
                    PurePosixPath(path).is_absolute() or PureWindowsPath(path).is_absolute()):
                raise ValueError("结果路径无效")
            if type(size) is not int or not 0 <= size <= 2 * 1024 * 1024:
                raise ValueError("结果长度无效")
            if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise ValueError("结果摘要无效")
            if device in (None, "server"):
                source = Path(path).resolve(strict=True)
                if not source.is_file() or not source.is_relative_to(self.local_root):
                    raise ValueError("本机结果路径越界")
            data = self.artifacts.read_file(device, path, size, digest)
            return {"ok": True, "data": base64.b64encode(data).decode("ascii")}
        raise ValueError("未知产物动作")
