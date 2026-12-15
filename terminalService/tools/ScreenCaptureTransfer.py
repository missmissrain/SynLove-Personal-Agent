"""功能：截取登记终端屏幕，按原协议并行回传PNG并校验，避免串行小块耗尽工具期限。

注册参数client为管理员客户端、root为私有运行根、device_facts为在线状态查询函数；默认8个只读并发、总期限110秒、
单张上限8MiB。每块仍为16KiB，不修改设备权限、图像质量或文件协议。
"""
import base64
import concurrent.futures
import hashlib
import json
import os
import re
import time
import uuid
from pathlib import Path
from kernel.terminal.TerminalGateway import TerminalGateway
from terminalService.fileTransfer.FileEndpoint import FileEndpoint
from terminalService.TerminalServerConfig import TerminalServerConfig


class ScreenCaptureTransfer:
    """只组织截图与只读传输，临时文件通过完整校验后才发布。"""

    def __init__(self, client, root, workers=8, timeout=110, *, device_facts, server_root=None):
        """client/root为管理入口和运行根；device_facts查询设备事实；server_root为服务器配置主仓根。"""
        self.client, self.root = client, Path(root)
        self.workers, self.timeout = workers, timeout
        self.device_facts = device_facts
        self.server_root = Path(server_root) if server_root is not None else Path(__file__).resolve().parents[2]
        self.gateway = TerminalGateway(self.server_root, client=client)

    def capture_screen(self, target):
        """target为已登记在线设备ID；返回真实截图文件，失败包含阶段、错误码及原请求编号。"""
        started = time.monotonic()
        deadline = started + self.timeout
        phase, temp = "capture", None
        try:
            devices = self.device_facts()["devices"]
            device = next((item for item in devices if item["id"] == target), None)
            if not device or device.get("online") is not True or "screen.capture" not in device.get("capabilities", []):
                raise ValueError("目标设备当前没有可用的截图能力")
            config = TerminalServerConfig(self.server_root)
            server = config.read() if config.path.is_file() else None
            stream = "file.stream" in device.get("capabilities", []) and server is not None
            local = server is not None and target == (server.get("hostDeviceId") or "server")
            if stream:
                from terminalService.fileTransfer.StreamFileClient import StreamFileClient
                client = StreamFileClient(server,
                    device_info=lambda ident: self.lookup_device_info(ident))
                try:
                    meta = client.execute_file(target, {"action": "capture"},
                                               timeout=self.remaining_time(deadline))
                finally:
                    client.close()
            else:
                meta = self.gateway.dispatch(target, "screen_capture",
                                                   wait_seconds=min(45, self.remaining_time(deadline)))
            if not meta.get("ok"):
                return {**meta, "ok": False, "stage": phase, "errorCode": "SCREEN_CAPTURE_FAILED"}
            phase = "transfer"
            size, digest = meta.get("bytes"), meta.get("sha256", "")
            if type(size) is not int or not 0 < size <= 8 * 1024 * 1024 or not re.fullmatch(r"[a-f0-9]{64}", digest):
                raise ValueError("截图大小或摘要无效")
            path = FileEndpoint(remote=True).normalize_path(meta["path"])
            folder = self.root / "runtime" / "terminalScreenshots"
            folder.mkdir(parents=True, exist_ok=True)
            final = folder / (uuid.uuid4().hex + ".png")
            temp = final.with_suffix(".part")
            with temp.open("xb") as writer:
                # map按偏移顺序产出，终端仍串行执行每块读取；网络等待可合并到同一轮心跳。
                if stream:
                    writer.write(meta["rawData"])
                else:
                    with concurrent.futures.ThreadPoolExecutor(max_workers=self.workers) as pool:
                        for start in range(0, size, self.workers * 16384):
                            self.remaining_time(deadline)
                            blocks = pool.map(lambda offset: self.read_block(target, path, offset, size, deadline),
                                              range(start, min(size, start + self.workers * 16384), 16384))
                            for data in blocks:
                                self.remaining_time(deadline)
                                writer.write(data)
                writer.flush()
                os.fsync(writer.fileno())
            phase = "verify"
            raw = temp.read_bytes()
            if len(raw) != size or hashlib.sha256(raw).hexdigest() != digest or not raw.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("截图PNG或SHA-256校验失败，未发布")
            self.remaining_time(deadline)
            temp.replace(final)
            temp = None
            transport = "vps-binary-stream" if stream else "local" if local else "signed-relay"
            result = {"ok": True, "source": target, "sourcePath": path, "target": "local",
                    "targetPath": str(final), "bytes": size, "sha256": digest, "verified": True,
                    "format": "png", "transport": transport,
                    "elapsedSeconds": round(time.monotonic() - started, 2)}
            if "geometry" in meta:
                result["geometry"] = meta["geometry"]
            return result
        except Exception as exc:
            code = "SCREEN_" + phase.upper() + ("_TIMEOUT" if isinstance(exc, TimeoutError) else "_FAILED")
            return {"ok": False, "stage": phase, "errorCode": code,
                    "error": str(exc) if isinstance(exc, (ValueError, TimeoutError)) else type(exc).__name__}
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)

    def lookup_device_info(self, device):
        """device为终端ID；经终端管理HTTP读取签名公钥，不访问设备库文件。"""
        value = self.client.request_json("GET", "/v1/device-identity/" + device)
        return value.get("device") or {}

    def read_block(self, target, path, offset, size, deadline):
        """target/path指定截图；offset/size为有界偏移和总大小，deadline为整次工具期限。"""
        count = min(16384, size - offset)
        value = self.gateway.dispatch(target, "file", {
            "action": "read", "path": path, "offset": offset, "size": count}, nested=True,
            wait_seconds=min(30, self.remaining_time(deadline)))
        if not value.get("ok"):
            ident = value.get("requestId", "")
            raise TimeoutError("截图分块未确认；请求编号：" + ident) if value.get("pending") else ValueError(
                "截图分块读取失败：" + str(value.get("error", "unknown")))
        data = base64.b64decode(value["data"], validate=True)
        if len(data) != count or value.get("bytes") != count:
            raise ValueError("截图分块不完整")
        return data

    def remaining_time(self, deadline):
        """deadline为单调时钟截止点；超时停止排队，不重复截图或重放命令。"""
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("截图回传超过总期限，未自动重试")
        return left
