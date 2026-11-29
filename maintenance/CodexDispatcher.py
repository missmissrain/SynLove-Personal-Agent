"""Codex执行设备路由：默认天选，确认离线后才使用服务器；已提交任务不跨设备重放。

参数root为主仓库，settings为私有自迭代配置；复用签名命令及16KiB文件传输。
维护源码与补丁均校验SHA256。任务状态保存到runtime/codexDispatch，禁止失联即重复提交。
"""
import base64
import hashlib
import json
import os
import shutil
import sys
import time
import zipfile
from pathlib import Path


class CodexDispatcher:
    """为skill与代码维护提供统一独立上下文执行器。"""

    def __init__(self, root, settings):
        """root为主仓库；settings含primaryDevice、fallbackLocal、primaryInbox与timeoutSec。"""
        self.root, self.settings = Path(root), dict(settings)
        # 收件箱允许用环境变量指向终端目录；这里统一展开，未展开则明确报错。
        inbox = str(self.settings.get("primaryInbox") or "")
        if inbox:
            inbox = os.path.expandvars(inbox)
            if "%" in inbox or not os.path.isabs(inbox):
                raise RuntimeError("primaryInbox 未解析为绝对路径：" + inbox)
            self.settings["primaryInbox"] = inbox
        config = self.root / "config/terminalConnection.json"
        bridge = json.loads(config.read_text(encoding="utf-8-sig"))
        repo = (self.root / (bridge.get("repositoryRoot") or "../terminal-pc")).resolve()
        if not repo.is_absolute():
            repo = self.root / repo
        sys.path.insert(0, str(repo))
        from terminalConnection.client.TerminalApiClient import TerminalApiClient
        from terminalConnection.client.CodexJob import CodexJob
        self.client = TerminalApiClient(bridge)
        self.local = CodexJob(self.root / "runtime/maintenanceExecutor")
        self.home = self.root / "runtime/codexDispatch"
        self.home.mkdir(parents=True, exist_ok=True)

    def select_device(self):
        """查询真实设备状态；管理器不可达不视为天选离线，避免两端重复执行。"""
        device = self.settings.get("primaryDevice", "tianxuanLaptop")
        if device == "server":
            return None
        rows = self.client.request_json("GET", "/v1/devices")["devices"]
        found = next((r for r in rows if r["id"] == device), None)
        if found and found.get("online"):
            if "coding.run" not in found.get("capabilities", []):
                raise RuntimeError("首选终端在线但未更新编码能力，不能误判为离线")
            return device
        if self.settings.get("fallbackLocal", True):
            return None
        raise RuntimeError("首选终端离线，且本机兜底已关闭")

    def remote_request(self, device, kind, args):
        """device为已选终端，kind为固定协议；pending保留请求ID，不重新提交。"""
        value = self.client.execute_command(device, {"type": kind, "params": args}, wait_seconds=45)
        if value.get("pending"):
            raise RuntimeError("终端指令已提交尚未确认：" + str(value.get("requestId")))
        if not value.get("ok"):
            raise RuntimeError("终端执行失败：" + str(value.get("error", "unknown")))
        return value

    def upload_file(self, device, file, target):
        """file为本轮源码ZIP，target为终端收件箱路径；优先走 file.stream 直传，回退到分块命令。"""
        data = Path(file).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if device == "server":
            shutil.copyfile(file, target)
            if hashlib.sha256(Path(target).read_bytes()).hexdigest() != digest:
                raise RuntimeError("本机文件写入校验失败")
            return
        try:
            from fileTransfer.StreamFileClient import StreamFileClient
            config = self.root / "config" / "terminalConnection.json"
            bridge = json.loads(config.read_text(encoding="utf-8-sig"))
            repo = (self.root / (bridge.get("repositoryRoot") or "../terminal-pc")).resolve()
            server_config = json.loads((repo / "config" / "ServerConfig.json").read_text("utf-8-sig"))
            for name in ("runtimeDir", "keyPath", "tlsCaFile"):
                if server_config.get(name) and not os.path.isabs(server_config[name]):
                    server_config[name] = str((repo / server_config[name]).resolve())
            total = len(data)
            # 固定 uploadId：重试与断线都命中手机端同一个暂存文件，从已写入位置继续。
            upload_id = hashlib.md5((str(device) + "|" + str(target) + "|" + digest)
                                    .encode("utf-8")).hexdigest()
            attempts = 0
            while True:
                stream = StreamFileClient(server_config)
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
        begin = self.remote_request(device, "file", {"action": "begin", "path": target})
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
                        self.remote_request(device, "file", payload)
                        last_error = None
                        break
                    except RuntimeError as error:
                        last_error = error
                        time.sleep(1 + attempt)
                if last_error is not None:
                    raise last_error
                digest.update(part)
                offset += len(part)
        self.remote_request(device, "file", {"action": "commit", "uploadId": ident,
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
                from fileTransfer.StreamFileClient import StreamFileClient
                bridge = json.loads((self.root / "config" / "terminalConnection.json").read_text(encoding="utf-8-sig"))
                repo = (self.root / (bridge.get("repositoryRoot") or "../terminal-pc")).resolve()
                server_config = json.loads((repo / "config" / "ServerConfig.json").read_text("utf-8-sig"))
                for key in ("runtimeDir", "keyPath", "tlsCaFile"):
                    if server_config.get(key) and not os.path.isabs(server_config[key]):
                        server_config[key] = str((repo / server_config[key]).resolve())
                stream = StreamFileClient(server_config)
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
                row = self.remote_request(device, "file", {"action": "read", "path": path,
                    "offset": len(data), "size": min(16384, size - len(data))})
                chunk = base64.b64decode(row["data"], validate=True)
                if not chunk:
                    raise RuntimeError("远端产物提前结束")
                data.extend(chunk)
            data = bytes(data)
        if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
            raise RuntimeError("Codex产物校验失败")
        return data

    def execute_task(self, prompt, work=None, timeout=None):
        """prompt为脱敏任务，work为可选隔离源码；返回独立Codex结果及可选补丁。"""
        timeout = min(3600, max(30, int(timeout or self.settings.get("timeoutSec", 900))))
        archive = None
        digest = hashlib.sha256(prompt.encode("utf-8"))
        if work is not None:
            archive = self.home / ("source-" + str(time.time_ns()) + ".zip")
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as writer:
                skip = {"node_modules", ".venv", "__pycache__", "dist", "build", "coverage",
                        "runtime", "fork", ".pytest_cache", "target"}
                # 终端对源码包有 100MB/10000 文件预算；只收代码与文本，二进制素材不进包。
                allow = {".ts", ".tsx", ".js", ".mjs", ".cjs", ".py", ".json", ".md", ".yml",
                         ".yaml", ".toml", ".txt", ".css", ".html", ".sql", ".sh", ".cmd",
                         ".ps1", ".bat", ".gradle", ".xml", ".properties", ".kt", ".java",
                         ".gitignore", ".env.example", ".editorconfig", ".lock"}
                for file in sorted(Path(work).rglob("*")):
                    rel = file.relative_to(work)
                    if any(part in skip for part in rel.parts):
                        continue
                    if file.is_file() and file.suffix.lower() in allow and ".git" not in rel.parts:
                        writer.write(file, rel.as_posix())
                        digest.update(rel.as_posix().encode())
                        digest.update(file.read_bytes())
        ident = digest.hexdigest()[:32]
        receipt = self.home / (ident + ".json")
        if receipt.exists():
            record = json.loads(receipt.read_text(encoding="utf-8"))
            device = record["device"]
            submitted = record.get("submitted", False)
        else:
            device, submitted = self.select_device(), False
        engine = str(self.settings.get("engine") or "codex")
        kind = "opencode_job" if engine == "opencode" else "codex_job"
        request = {"action": "start", "jobId": ident, "prompt": prompt, "timeoutSec": timeout}
        if archive:
            if device is None:
                request["archive"] = str(archive)
            else:
                target = str(Path(self.settings["primaryInbox"]) / (ident + ".zip"))
                if not submitted:
                    self.upload_file(device, archive, target)
                request["archive"] = target
        receipt.write_text(json.dumps({"device": device, "jobId": ident, "submitted": True,
                                       "state": "submission_started"}), encoding="utf-8")
        # jobId幂等；网络丢失重查同一jobId，不选择另一设备。
        value = (self.local.run_request(request) if device is None
                 else self.remote_request(device, kind, request))
        deadline = time.monotonic() + timeout + 120
        while value.get("state") not in ("done", "failed"):
            if time.monotonic() > deadline:
                raise RuntimeError("Codex结果未确认，保留任务ID：" + ident)
            time.sleep(2)
            query = {"action": "status", "jobId": ident}
            value = (self.local.run_request(query) if device is None
                     else self.remote_request(device, kind, query))
        receipt.write_text(json.dumps({"device": device, "jobId": ident, "submitted": True,
                                       "state": value["state"]}), encoding="utf-8")
        if value["state"] != "done":
            raise RuntimeError("编码独立任务失败：" + value.get("error", "unknown"))
        output = self.read_file(device, value["resultPath"], value["resultBytes"], value["resultSha256"]).decode("utf-8")
        patch = self.read_file(device, value["patchPath"], value["patchBytes"], value["patchSha256"]) if work is not None else None
        return {"text": output, "patch": patch, "device": device or "server", "jobId": ident}
