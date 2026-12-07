"""Codex执行设备路由：默认天选，确认离线后才使用服务器；已提交任务不跨设备重放。

参数root为主仓库，settings为私有自迭代配置；复用签名命令及16KiB文件传输。
维护源码与补丁均校验SHA256。任务状态保存到runtime/codexDispatch，禁止失联即重复提交。
"""
import hashlib
import re
import json
import os
import time
import zipfile
from contextlib import closing
from pathlib import Path

from files.TerminalArtifacts import TerminalArtifacts
from kernel.process.ServiceLease import ServiceLease
from kernel.terminal.TerminalGateway import TerminalGateway
from services.TerminalRepo import TerminalRepo


class CodingJobRouter:
    """为skill与代码维护提供统一独立上下文执行器。"""

    PROTOCOLS = {"codex": ("codex_job", "coding.run"), "opencode": ("opencode_job", "coding.opencode")}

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
        self.gateway = TerminalGateway(self.root)
        self.files = TerminalArtifacts(self.root, self.gateway)
        self.home = self.root / "runtime/codexDispatch"
        self.home.mkdir(parents=True, exist_ok=True)

    def select_device(self):
        """查询真实设备状态；管理器不可达不视为天选离线，避免两端重复执行。"""
        device = self.settings.get("primaryDevice", "tianxuanLaptop")
        if device == "server":
            return None
        rows = self.gateway.client().request_json("GET", "/v1/devices")["devices"]
        found = next((r for r in rows if r["id"] == device), None)
        if found and found.get("online"):
            _, capability = self.PROTOCOLS[self.settings.get("engine") or "codex"]
            if capability not in found.get("capabilities", []):
                raise RuntimeError("首选终端在线但未更新编码能力，不能误判为离线")
            return device
        if self.settings.get("fallbackLocal", True):
            return None
        raise RuntimeError("首选终端离线，且本机兜底已关闭")

    def remote_request(self, device, kind, args):
        """device为已选终端，kind为固定协议；pending保留请求ID，不重新提交。"""
        value = self.gateway.dispatch(device, kind, args, nested=True)
        if value.get("pending"):
            raise RuntimeError("终端指令已提交尚未确认：" + str(value.get("requestId")))
        if not value.get("ok"):
            raise RuntimeError("终端执行失败：" + str(value.get("error", "unknown")))
        return value

    def status_request(self, device, kind, args, local=None):
        """device/kind 为已绑定路由；args 为查询请求；允许终端返回 pending 供轮询继续。"""
        value = (local.run_request(args) if local is not None else
                 self.gateway.dispatch(device, kind, args, nested=True))
        if value.get("pending"):
            return {"state": "running", "pending": True}
        if not value.get("ok", True):
            raise RuntimeError("终端状态查询失败：" + str(value.get("error", "unknown")))
        return value

    def local_job(self, engine):
        """engine 为持久化回执绑定的引擎；按需使用本机终端作业执行器。"""
        TerminalRepo(self.root).ensure_importable()
        from terminalConnection.client.CodingJob import CodingJob
        return CodingJob(self.root / "runtime/maintenanceExecutor", engine)

    @staticmethod
    def save_receipt(path, value):
        """path 为任务回执路径，value 为绑定设备、引擎和任务状态；原子替换。"""
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(value), encoding="utf-8")
        tmp.replace(path)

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
        with closing(ServiceLease(self.home / (ident + ".lock")).acquire()):
            return self.run_locked(ident, prompt, archive, timeout)

    @staticmethod
    def _validate_job_id(job_id):
        """job_id 为持久任务标识；校验为 32 位十六进制，避免路径穿越。"""
        if not isinstance(job_id, str) or not re.fullmatch("[0-9a-f]{32}", job_id):
            raise ValueError("任务ID无效")
        return job_id

    def start_task(self, prompt, timeout=None):
        """prompt 为编码任务提示词；只提交一次异步任务并返回持久 jobId。"""
        if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 100000:
            raise ValueError("prompt为空或过长")
        timeout = min(3600, max(30, int(timeout or self.settings.get("timeoutSec", 900))))
        engine = self.settings.get("engine") or "codex"
        if engine not in self.PROTOCOLS:
            raise ValueError("未知编码引擎")
        clean = prompt.strip()
        ident = hashlib.sha256(clean.encode("utf-8")).hexdigest()[:32]
        receipt = self.home / (ident + ".json")
        if receipt.exists():
            return self.status_task(ident, engine)
        device = self.select_device()
        kind, _ = self.PROTOCOLS[engine]
        request = {"action": "start", "jobId": ident, "prompt": clean, "timeoutSec": timeout}
        record = {"device": device, "engine": engine, "jobId": ident, "submitted": True,
                  "state": "submission_started", "promptSha256": hashlib.sha256(clean.encode("utf-8")).hexdigest()}
        self.save_receipt(receipt, record)
        local = self.local_job(engine) if device is None else None
        value = (local.run_request(request) if local is not None else
                 self.gateway.dispatch(device, kind, request, nested=True))
        if not value.get("ok") and not value.get("pending"):
            self.save_receipt(receipt, {**record, "state": "failed", "error": value.get("error", "unknown")})
            raise RuntimeError("编码任务提交失败：" + str(value.get("error", "unknown")))
        state = value.get("state", "pending" if value.get("pending") else "queued")
        self.save_receipt(receipt, {**record, "state": state, "requestId": value.get("requestId")})
        return {"ok": True, "jobId": ident, "device": device or "server", "engine": engine,
                "state": state, "pending": bool(value.get("pending"))}

    def status_task(self, job_id, engine=None):
        """job_id 为已提交任务；沿用回执设备和引擎查询状态，不重新提交任务。"""
        self._validate_job_id(job_id)
        receipt = self.home / (job_id + ".json")
        if not receipt.is_file():
            raise FileNotFoundError("任务不存在：" + job_id)
        record = json.loads(receipt.read_text(encoding="utf-8"))
        target_engine = record.get("engine") or engine or self.settings.get("engine") or "codex"
        if target_engine not in self.PROTOCOLS:
            raise ValueError("未知编码引擎")
        if engine is not None and engine != target_engine:
            raise ValueError("任务引擎与回执不一致")
        device = record.get("device")
        local = self.local_job(target_engine) if device is None else None
        value = self.status_request(device, self.PROTOCOLS[target_engine][0],
                                   {"action": "status", "jobId": job_id}, local)
        state = value.get("state", record.get("state", "unknown"))
        self.save_receipt(receipt, {**record, "state": state, "resultPath": value.get("resultPath"),
                                    "resultBytes": value.get("resultBytes"), "resultSha256": value.get("resultSha256"),
                                    "patchPath": value.get("patchPath"), "patchBytes": value.get("patchBytes"),
                                    "patchSha256": value.get("patchSha256"), "error": value.get("error")})
        return {"ok": True, "jobId": job_id, "device": device or "server", "engine": target_engine,
                **value}

    def cancel_task(self, job_id, engine=None):
        """job_id 为已提交任务标识；engine 可指定编码引擎，按持久回执取消原设备任务。"""
        if not isinstance(job_id, str) or len(job_id) != 32 or any(c not in "0123456789abcdef" for c in job_id):
            raise ValueError("任务ID无效")
        receipt = self.home / (job_id + ".json")
        if not receipt.is_file():
            raise FileNotFoundError("任务不存在：" + job_id)
        record = json.loads(receipt.read_text(encoding="utf-8"))
        target_engine = record.get("engine") or engine or self.settings.get("engine") or "codex"
        if target_engine not in self.PROTOCOLS:
            raise ValueError("未知编码引擎")
        if engine is not None and engine != target_engine:
            raise ValueError("任务引擎与取消入口不一致")
        device = record.get("device")
        request = {"action": "cancel", "jobId": job_id}
        value = (self.local_job(target_engine).run_request(request) if device is None
                 else self.remote_request(device, self.PROTOCOLS[target_engine][0], request))
        if value.get("ok") is not True:
            raise RuntimeError("编码任务取消被拒绝")
        # 不覆写路由回执；执行线程可能同时完成，取消响应不能覆盖终态。
        return {"ok": True, "jobId": job_id, "device": device or "server",
                "engine": target_engine, "state": value.get("state", "cancelling")}

    def run_locked(self, ident, prompt, archive, timeout):
        """ident 为已加锁任务；prompt/archive/timeout 用于同一路由的启动与查询。"""
        receipt = self.home / (ident + ".json")
        engine = self.settings.get("engine") or "codex"
        if engine not in self.PROTOCOLS:
            raise ValueError("未知编码引擎")
        resumed = receipt.exists()
        if resumed:
            record = json.loads(receipt.read_text(encoding="utf-8"))
            device = record["device"]
            engine = record.get("engine") or engine
            submitted = record.get("submitted", False)
        else:
            device, submitted = self.select_device(), False
        kind, _ = self.PROTOCOLS[engine]
        local = self.local_job(engine) if device is None else None
        if resumed and submitted:
            # 已有提交回执时只查状态；网络重试不得再次发送 start 或重复上传源码包。
            request = {"action": "status", "jobId": ident}
            value = self.status_request(device, kind, request, local)
            record = {**record, "state": "querying"}
        else:
            request = {"action": "start", "jobId": ident, "prompt": prompt, "timeoutSec": timeout}
            if archive:
                if device is None:
                    request["archive"] = str(archive)
                else:
                    target = str(Path(self.settings["primaryInbox"]) / (ident + ".zip"))
                    self.files.upload_file(device, archive, target)
                    request["archive"] = target
            record = {"device": device, "engine": engine, "jobId": ident, "submitted": True,
                      "archive": request.get("archive"), "state": "submission_started"}
            self.save_receipt(receipt, record)
            # 首次提交由统一入口负责；若只收到 pending，回执保留给下次状态查询。
            value = (local.run_request(request) if local is not None
                     else self.remote_request(device, kind, request))
        deadline = time.monotonic() + timeout + 120
        while value.get("state") not in ("done", "failed"):
            if time.monotonic() > deadline:
                raise RuntimeError("Codex结果未确认，保留任务ID：" + ident)
            time.sleep(2)
            query = {"action": "status", "jobId": ident}
            value = self.status_request(device, kind, query, local)
        self.save_receipt(receipt, {**record, "state": value["state"],
                                    "resultPath": value.get("resultPath"),
                                    "resultBytes": value.get("resultBytes"),
                                    "resultSha256": value.get("resultSha256"),
                                    "patchPath": value.get("patchPath"),
                                    "patchBytes": value.get("patchBytes"),
                                    "patchSha256": value.get("patchSha256")})
        if value["state"] != "done":
            raise RuntimeError("编码独立任务失败：" + value.get("error", "unknown"))
        output = self.files.read_file(device, value["resultPath"], value["resultBytes"], value["resultSha256"]).decode("utf-8")
        patch = self.files.read_file(device, value["patchPath"], value["patchBytes"], value["patchSha256"]) if archive else None
        return {"text": output, "patch": patch, "device": device or "server", "jobId": ident}
