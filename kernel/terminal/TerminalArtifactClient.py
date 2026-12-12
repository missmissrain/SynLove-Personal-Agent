"""终端文件编排的共享 HTTP 客户端。

功能：让编码插件按明确路径和摘要请求终端服务上传或读取，服务端持有实际传输实现。
注册参数：root 为项目根；gateway 为可注入的终端管理客户端，默认从桥接配置创建。
"""

import base64
import hashlib
from pathlib import Path

from kernel.terminal.TerminalGateway import TerminalGateway


class TerminalArtifactClient:
    """只负责产物请求与回执校验，不打开终端私有库。"""

    def __init__(self, root, gateway=None):
        """root 为项目根；gateway 为可注入的共享终端指令出口。"""
        self.gateway = gateway or TerminalGateway(root)

    def upload_file(self, device, file, target):
        """device 为目标设备；file 为本机源码包，target 为远端目标路径。"""
        reply = self.gateway.client().request_json("POST", "/v1/artifacts",
            {"action": "upload", "device": device, "source": str(Path(file).resolve()),
             "target": str(target)}, timeout=86400)
        if reply.get("ok") is not True:
            raise RuntimeError("终端服务未确认上传")

    def probe_transfer(self, device):
        """device 为显式选定的远端 PC；请求所属服务生成、传输并清理独占测试文件。"""
        return self.gateway.client().request_json("POST", "/v1/artifacts",
            {"action": "probe", "device": device}, timeout=300)

    def read_file(self, device, path, size, digest):
        """device/path 为产物来源；size/digest 为预期字节数和 SHA-256。"""
        reply = self.gateway.client().request_json("POST", "/v1/artifacts",
            {"action": "read", "device": device, "path": str(path),
             "size": size, "sha256": digest}, timeout=86400)
        if reply.get("ok") is not True or not isinstance(reply.get("data"), str):
            raise RuntimeError("终端服务未返回产物")
        data = base64.b64decode(reply["data"], validate=True)
        if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
            raise RuntimeError("终端产物回执校验失败")
        return data
