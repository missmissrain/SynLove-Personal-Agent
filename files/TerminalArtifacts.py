"""功能：统一维护产物、OTA 与探针使用的文件双工传输。
实现：使用已有 VPS 流式和小文件兼容通道，校验摘要及长度。
注册参数：root 为项目根；gateway 可注入终端指令出口。
"""

import base64
import hashlib
import json
import os
import shutil
import time
from pathlib import Path

from kernel.terminal.TerminalGateway import TerminalGateway
from services.TerminalRepo import TerminalRepo


class TerminalArtifacts:
    """跨机文件传输，与编码任务调度分离。"""

    def __init__(self, root, gateway=None):
        """root 为项目根；gateway 默认使用统一终端指令出口。"""
        self.terminal = TerminalRepo(root)
        self.gateway = gateway or TerminalGateway(root)

    def remote_request(self, device, action):
        """device 为设备 ID；action 为固定文件动作，返回已确认的回执。"""
        value = self.gateway.dispatch(device, "file", action, nested=True)
        if value.get("pending"):
            raise RuntimeError("文件指令已提交尚未确认：" + str(value.get("requestId")))
        if not value.get("ok"):
            raise RuntimeError("终端文件操作失败：" + str(value.get("error", "unknown")))
        return value

    def open_stream(self):
        """无参数；解析终端流式配置，并为本次传输建立独立客户端。"""
        repo = self.terminal.ensure_importable()
        from fileTransfer.StreamFileClient import StreamFileClient
        config = json.loads((repo / "config/ServerConfig.json").read_text(encoding="utf-8-sig"))
        for name in ("runtimeDir", "keyPath", "tlsCaFile"):
            if config.get(name) and not os.path.isabs(config[name]):
                config[name] = str((repo / config[name]).resolve())
        return StreamFileClient(config)

    def upload_file(self, device, file, target):
        """device 为目的设备；file 和 target 为源与目标，流式失败时小文件可走分块命令。"""
        data = Path(file).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if device == "server":
            shutil.copyfile(file, target)
            if hashlib.sha256(Path(target).read_bytes()).hexdigest() != digest:
                raise RuntimeError("本机文件写入校验失败")
            return
        try:
            total = len(data)
            # 固定 uploadId：重试与断线都命中手机端同一个暂存文件，从已写入位置继续。
            upload_id = hashlib.md5((str(device) + "|" + str(target) + "|" + digest)
                                    .encode("utf-8")).hexdigest()
            attempts = 0
            while True:
                stream = self.open_stream()
                try:
                    begin = stream.execute_file(device, {"action": "begin", "path": target,
                                                         "overwrite": True,
                                                         "uploadId": upload_id}, timeout=60)
                    if not isinstance(begin, dict) or not begin.get("uploadId"):
                        raise RuntimeError("终端未确认流式上传")
                    offset = int(begin.get("staged") or 0)
                    if offset < 0 or offset > total:
                        offset = 0
                    while offset < total:
                        # 1MiB 窗口：手机端 base64 峰值更低，断线也只损失一个窗口。
                        piece = data[offset:offset + 1024 * 1024]
                        written = stream.execute_file(device, {"action": "write", "uploadId": upload_id,
                                                               "offset": offset}, piece, timeout=180)
                        if isinstance(written, dict) and written.get("ok") is False:
                            raise RuntimeError("流式写入失败")
                        offset += len(piece)
                    committed = stream.execute_file(device, {"action": "commit",
                                                             "uploadId": upload_id,
                                                             "sha256": digest,
                                                             "overwrite": True}, timeout=180)
                    if isinstance(committed, dict) and committed.get("ok") is False:
                        raise RuntimeError("流式提交失败")
                    return
                except Exception as error:  # noqa: BLE001
                    attempts += 1
                    print("  流式上传中断，第 %d 次续传：%s" % (attempts, type(error).__name__),
                          flush=True)
                    if attempts >= 8:
                        raise
                    time.sleep(2 + attempts)
                finally:
                    stream.close()
        except Exception as error:
            # 大文件走 16KB 分块命令必然超时，直接抛出交给上层整轮重试。
            if len(data) > 8 * 1024 * 1024:
                raise
            print("  file.stream 直传失败，回退分块命令：", type(error).__name__, flush=True)
        begin = self.remote_request(device, {"action": "begin", "path": target})
        ident, offset = begin["uploadId"], 0
        digest = hashlib.sha256()
        with Path(file).open("rb") as stream:
            for part in iter(lambda: stream.read(16384), b""):
                payload = {"action": "write", "uploadId": ident,
                           "offset": offset, "data": base64.b64encode(part).decode()}
                # 分块写入偶发“提交未确认”，同一 offset 重试是幂等的（服务端会核对内容）。
                last_error = None
                for attempt in range(3):
                    try:
                        self.remote_request(device, payload)
                        last_error = None
                        break
                    except RuntimeError as error:
                        last_error = error
                        time.sleep(1 + attempt)
                if last_error is not None:
                    raise last_error
                digest.update(part)
                offset += len(part)
        self.remote_request(device, {"action": "commit", "uploadId": ident,
                                             "sha256": digest.hexdigest()})

    def read_file(self, device, path, size, digest):
        """读取完成产物，校验长度及SHA256；超过2MiB拒绝，不将源码输出塞进模型上下文。"""
        if size > 2 * 1024 * 1024 or size < 0:
            raise RuntimeError("Codex产物超限")
        if device is None or device == "server":
            data = Path(path).read_bytes()
        else:
            data = None
            try:
                stream = self.open_stream()
                try:
                    buf = bytearray()
                    while len(buf) < size:
                        window = min(4 * 1024 * 1024, size - len(buf))
                        row = stream.execute_file(device, {"action": "read", "path": path,
                                                           "offset": len(buf), "size": window}, timeout=180)
                        if isinstance(row, dict) and row.get("ok") is False:
                            raise RuntimeError("流式读取被拒绝")
                        chunk = row.get("rawData", b"") if isinstance(row, dict) else b""
                        if not chunk:
                            raise RuntimeError("远端提前结束")
                        buf.extend(chunk)
                    data = bytes(buf)
                finally:
                    stream.close()
            except Exception:
                data = None
        if data is None:
            data = bytearray()
            while len(data) < size:
                row = self.remote_request(device, {"action": "read", "path": path,
                    "offset": len(data), "size": min(16384, size - len(data))})
                chunk = base64.b64decode(row["data"], validate=True)
                if not chunk:
                    raise RuntimeError("远端产物提前结束")
                data.extend(chunk)
            data = bytes(data)
        if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
            raise RuntimeError("Codex产物校验失败")
        return data
