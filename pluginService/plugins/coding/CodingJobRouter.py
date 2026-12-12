"""Codex执行设备路由：默认天选，确认离线后才使用服务器；已提交任务不跨设备重放。

参数root为主仓库，settings为私有自迭代配置；复用签名命令及16KiB文件传输。
维护源码与补丁均校验SHA256。任务状态保存到runtime/codexDispatch，禁止失联即重复提交。
"""
import hashlib
import json
import os
import time
import zipfile
from contextlib import closing
from pathlib import Path

from facts.FactsClient import facts_client
from kernel.terminal.TerminalArtifactClient import TerminalArtifactClient
from kernel.process.ServiceLease import ServiceLease
from kernel.terminal.TerminalGateway import TerminalGateway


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
        self.files = TerminalArtifactClient(self.root, self.gateway)
        self.home = self.root / "runtime/codexDispatch"
        self.home.mkdir(parents=True, exist_ok=True)

    def select_device(self):
        """无参数。根据 Facts 选择设备，仅在明确离线时允许本机兜底。"""
        device = self.settings.get("primaryDevice", "tianxuanLaptop")
        if device == "server":
            return "server"
        rows = facts_client(root=getattr(self, "root", None)).devices()["devices"]
        found = next((row for row in rows if row.get("id") == device), {})
        online = found.get("online")
        if type(online) is not bool:
            raise RuntimeError("首选终端在线状态待确认")
        if online:
            _, capability = self.PROTOCOLS[self.settings.get("engine") or "codex"]
            if capability not in found.get("capabilities", []):
                raise RuntimeError("首选终端在线但未更新编码能力，不能误判为离线")
            return device
        if self.settings.get("fallbackLocal", True):
            return "server"
        raise RuntimeError("首选终端离线，且本机兜底已关闭")

    def remote_request(self, device, kind, args):
        """device为已选终端，kind为固定协议；pending保留请求ID，不重新提交。"""
        value = self.gateway.dispatch(device, kind, args, nested=True)
        if value.get("pending"):
            raise RuntimeError("终端指令已提交尚未确认：" + str(value.get("requestId")))
        if not value.get("ok"):
            raise RuntimeError("终端执行失败：" + str(value.get("error", "unknown")))
        return value

    def status_request(self, device, kind, args):
        """device/kind 为已绑定路由；args 为查询请求；允许终端返回 pending 供轮询继续。"""
        value = self.gateway.dispatch(device or "server", kind, args, nested=True)
        if value.get("pending"):
            return {"state": "running", "pending": True}
        if not value.get("ok", True):
            raise RuntimeError("终端状态查询失败：" + str(value.get("error", "unknown")))
        return value

    @staticmethod
    def save_receipt(path, value):
        """path 为任务回执路径，value 为绑定设备、引擎和任务状态；原子替换。"""
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(value), encoding="utf-8")
        tmp.replace(path)

    def _prepare_task(self, prompt, work=None):
        """prompt/work 为任务正文和可选工作区；返回源码包路径与稳定任务 ID。"""
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("编码提示词不能为空")
        archive = None
        # 同一内容沿既有回执查询；设置变化不能让未知状态的任务再次启动。
        digest = hashlib.sha256(prompt.encode("utf-8"))
        if work is not None:
            archive = self.home / ("source-" + str(time.time_ns()) + ".zip")
            try:
                with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as writer:
                    skip = {"node_modules", ".venv", "__pycache__", "dist", "build", "coverage",
                            "runtime", "fork", ".pytest_cache", "target"}
                    allow = {".ts", ".tsx", ".js", ".mjs", ".cjs", ".py", ".json", ".md", ".yml",
                             ".yaml", ".toml", ".txt", ".css", ".html", ".sql", ".sh", ".cmd",
                             ".ps1", ".bat", ".gradle", ".xml", ".properties", ".kt", ".java",
                             ".gitignore", ".env.example", ".editorconfig", ".lock"}
                    for file in sorted(Path(work).rglob("*")):
                        rel = file.relative_to(work)
                        if any(part in skip for part in rel.parts):
                            continue
                        if file.is_symlink():
                            raise ValueError("源码工作区包含链接文件")
                        if file.is_file() and file.suffix.lower() in allow and ".git" not in rel.parts:
                            digest.update(rel.as_posix().encode())
                            with file.open("rb") as source, writer.open(rel.as_posix(), "w") as output:
                                while chunk := source.read(1024 * 1024):
                                    output.write(chunk)
                                    digest.update(chunk)
            except BaseException:
                archive.unlink(missing_ok=True)
                raise
        return archive, digest.hexdigest()[:32]

    def start_task(self, prompt, work=None, timeout=None):
        """prompt/work/timeout 为任务参数；提交一次并立即返回持久任务回执。"""
        timeout = min(3600, max(30, int(timeout or self.settings.get("timeoutSec", 900))))
        archive, ident = self._prepare_task(prompt, work)
        with closing(ServiceLease(self.home / (ident + ".lock")).acquire()):
            value = self.run_locked(ident, prompt, archive, timeout)
        return {"ok": True, "jobId": ident, "state": value.get("state", "running"),
                "device": value.get("device", "server"), "engine": value.get("engine")}

    def status_task(self, job_id):
        """job_id 为持久任务 ID；沿回执路由查询状态并返回可序列化状态。"""
        if not isinstance(job_id, str) or len(job_id) != 32 or any(c not in "0123456789abcdef" for c in job_id):
            raise ValueError("任务ID无效")
        receipt = self.home / (job_id + ".json")
        if not receipt.is_file():
            raise FileNotFoundError("任务不存在：" + job_id)
        record = json.loads(receipt.read_text(encoding="utf-8"))
        engine = record.get("engine") or self.settings.get("engine") or "codex"
        if engine not in self.PROTOCOLS:
            raise ValueError("未知编码引擎")
        device = record.get("device")
        request = {"action": "status", "jobId": job_id}
        value = self.status_request(device, self.PROTOCOLS[engine][0], request)
        state = value.get("state", record.get("state", "unknown"))
        self.save_receipt(receipt, {**record, "state": state,
                                    **{key: value.get(key) for key in
                                       ("resultPath", "resultBytes", "resultSha256", "patchPath", "patchBytes", "patchSha256")
                                       if key in value}})
        return {"ok": True, "jobId": job_id, "state": state, "device": device or "server",
                "engine": engine, "error": value.get("error")}

    def result_task(self, job_id, with_patch=False):
        """job_id 为已完成任务；with_patch 为源码维护任务开关，沿持久回执领取原设备产物。"""
        state = self.status_task(job_id)
        if state["state"] != "done":
            raise RuntimeError("编码任务尚未完成：" + state["state"])
        receipt = json.loads((self.home / (job_id + ".json")).read_text(encoding="utf-8"))
        device = receipt.get("device") or "server"
        output = self.files.read_file(device, receipt["resultPath"], receipt["resultBytes"],
                                      receipt["resultSha256"]).decode("utf-8")
        patch = (self.files.read_file(device, receipt["patchPath"], receipt["patchBytes"],
                                      receipt["patchSha256"]) if with_patch else None)
        return {"text": output, "patch": patch, "device": device, "jobId": job_id}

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
        value = self.remote_request(device or "server", self.PROTOCOLS[target_engine][0], request)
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
            if submitted and archive is not None:
                archive.unlink(missing_ok=True)
        else:
            device, submitted = self.select_device(), False
        kind, _ = self.PROTOCOLS[engine]
        device = device or "server"
        if resumed and submitted:
            # 已有提交回执时只查状态；网络重试不得再次发送 start 或重复上传源码包。
            request = {"action": "status", "jobId": ident}
            value = self.status_request(device, kind, request)
            record = {**record, "state": "querying"}
        else:
            request = {"action": "start", "jobId": ident, "prompt": prompt, "timeoutSec": timeout}
            if archive:
                if device == "server":
                    request["archive"] = str(archive)
                else:
                    target = str(Path(self.settings["primaryInbox"]) / (ident + ".zip"))
                    self.files.upload_file(device, archive, target)
                    request["archive"] = target
            record = {"device": device, "engine": engine, "jobId": ident, "submitted": True,
                      "archive": request.get("archive"), "state": "submission_started"}
            self.save_receipt(receipt, record)
            # 首次提交由统一入口负责；若只收到 pending，回执保留给下次状态查询。
            value = self.gateway.dispatch(device, kind, request, nested=True)
            if not value.get("pending") and not value.get("ok"):
                raise RuntimeError("终端编码任务启动失败：" + str(value.get("error", "unknown")))
        state = value.get("state", "running")
        self.save_receipt(receipt, {**record, "state": state})
        return {"state": state, "device": device or "server", "engine": engine}
