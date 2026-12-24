"""功能：终端服务所属的文件传输深度验证。
实现：在设备临时目录使用独占文件，服务内部完成上传、回读与清理；调用方不读取私有配置。
注册参数：root 为服务根，gateway 为设备指令统一出口；目标需显式提供 Windows PC 设备标识。
"""
import base64
import hashlib
import json
import tempfile
import uuid
from pathlib import Path, PureWindowsPath

from kernel.terminal.TerminalGateway import TerminalGateway
from terminalService.TerminalArtifacts import TerminalArtifacts


class TerminalTransferProbe:
    """文件自检只在所属服务执行，不对外开放任意本机上传源。"""

    def __init__(self, root, gateway=None):
        """root 为服务根；gateway 为可注入的统一终端网关。"""
        self.root = root
        self.gateway = gateway or TerminalGateway(root)

    def _powershell(self, device, script):
        """device 为明确目标；script 为固定测试脚本；仅接受已完成的成功命令回执。"""
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        reply = self.gateway.dispatch(device, "cmd", {
            "command": "powershell.exe -NoProfile -NonInteractive -EncodedCommand " + encoded,
            "timeoutSec": 30}, nested=True)
        if reply.get("ok") is not True or reply.get("pending") or reply.get("exitCode") != 0:
            raise RuntimeError("临时文件命令未确认")
        return self._strip_clixml(str(reply.get("stdout") or "").strip())

    @staticmethod
    def _strip_clixml(output):
        """output 为 Windows PowerShell 标准输出；剥离远端附加的 CLIXML 进度包装并保留正文。"""
        if "#< CLIXML" not in output:
            return output
        body = output.split("#< CLIXML", 1)[1]
        if "<Objs" in body:
            body = body.split("<Objs", 1)[0]
        return body.strip()

    def run(self, device):
        """device 为远端 PC 标识；生成无私人内容的小文件，回读校验后清理本轮文件。"""
        if not isinstance(device, str) or not device or device == "server":
            raise ValueError("文件探测需要明确的远端设备")
        encoded_folder = self._powershell(
            device,
            "[Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes([IO.Path]::GetTempPath()))",
        )
        try:
            folder = base64.b64decode(encoded_folder, validate=True).decode("utf-16-le")
        except (ValueError, UnicodeDecodeError):
            # 兼容旧终端：仅在 Base64 能力不存在时解析原来的 JSON 路径回执。
            folder = json.loads(self._powershell(device, "[IO.Path]::GetTempPath() | ConvertTo-Json -Compress"))
        base = PureWindowsPath(folder)
        if not base.is_absolute() or base.drive.startswith("\\\\") or ".." in base.parts:
            raise ValueError("设备临时目录无效")
        name = "synlove-probe-" + uuid.uuid4().hex + ".txt"
        target = str(base / name)
        payload = ("synlove-transfer-" + uuid.uuid4().hex).encode("ascii")
        digest = hashlib.sha256(payload).hexdigest()
        artifacts = TerminalArtifacts(self.root, gateway=self.gateway)
        try:
            with tempfile.TemporaryDirectory(prefix="synlove-transfer-probe-") as local:
                source = Path(local) / name
                source.write_bytes(payload)
                artifacts.upload_file(device, source, target)
                data = artifacts.read_file(device, target, len(payload), digest)
                ok = data == payload
        finally:
            literal = "'" + target.replace("'", "''") + "'"
            self._powershell(device, "$ErrorActionPreference='Stop'; if(Test-Path -LiteralPath " + literal +
                             "){Remove-Item -LiteralPath " + literal + " -Force}")
        return {"ok": ok, "bytes": len(payload), "sha256": digest, "cleaned": True}
