"""功能：插件服务内的维护与技能编码任务入口。
实现：验证内部任务范围，调用唯一编码插件执行器，把补丁发布成不透明附件 ID。
注册参数：root 为项目根，app 为插件应用，files 为插件附件仓储；补丁默认上限 2 MiB。
"""
import hashlib
import io
from pathlib import Path


class CodingTaskService:
    """承接主动服务提交的编码任务，不让调用方导入插件实现。"""

    MAX_PATCH = 2 * 1024 * 1024

    def __init__(self, root, app, files):
        """root 为项目根，app 为已装配插件，files 为所属附件仓储。"""
        self.root = Path(root).resolve()
        self.app = app
        self.files = files

    def run(self, body):
        """body 含目的、操作、路由和任务参数；启动、查询、取消或领取已完成产物。"""
        if not isinstance(body, dict) or body.get("purpose") not in ("skillReview", "nightlyMaintenance"):
            raise ValueError("编码任务目的无效")
        operation = body.get("operation")
        if operation not in ("start", "status", "result", "cancel"):
            raise ValueError("编码任务操作无效")
        prompt = body.get("prompt")
        if operation == "start" and (
                not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 100000):
            raise ValueError("编码提示词为空或过长")
        settings = body.get("settings")
        allowed = {"engine", "primaryDevice", "fallbackLocal", "timeoutSec", "primaryInbox"}
        if not isinstance(settings, dict) or set(settings) - allowed:
            raise ValueError("编码路由设置无效")
        if (settings.get("engine", "codex") not in ("codex", "opencode")
                or ("primaryDevice" in settings and not isinstance(settings["primaryDevice"], str))
                or ("fallbackLocal" in settings and type(settings["fallbackLocal"]) is not bool)
                or ("timeoutSec" in settings and (type(settings["timeoutSec"]) is not int
                    or not 30 <= settings["timeoutSec"] <= 3600))
                or ("primaryInbox" in settings and not isinstance(settings["primaryInbox"], str))):
            raise ValueError("编码路由参数无效")
        timeout = body.get("timeoutSec")
        if timeout is not None and (type(timeout) is not int or not 30 <= timeout <= 3600):
            raise ValueError("编码超时无效")
        work = body.get("work")
        if operation == "start":
            if body["purpose"] == "skillReview":
                if work is not None:
                    raise ValueError("技能复盘不得提交源码工作区")
            else:
                if not isinstance(work, str):
                    raise ValueError("维护任务缺少 fork 工作区")
                work = Path(work).resolve()
                if not work.is_relative_to(self.root / "fork") or not work.is_dir():
                    raise ValueError("维护工作区不属于受管 fork")
        elif work is not None or prompt is not None:
            raise ValueError("查询与取消不得重复提交源码或提示词")
        executor = self.app.plugin("coding").executor
        if operation == "start":
            return executor.start_task(settings, prompt.strip(), work, timeout)
        job_id = body.get("jobId")
        if (not isinstance(job_id, str) or len(job_id) != 32
                or any(char not in "0123456789abcdef" for char in job_id)):
            raise ValueError("编码任务 ID 无效")
        if operation == "status":
            return executor.status_task(settings, job_id)
        if operation == "cancel":
            return executor.cancel_task(settings, job_id)
        result = executor.result_task(settings, job_id,
                                      with_patch=body["purpose"] == "nightlyMaintenance")
        return self._publish_result(result)

    def _publish_result(self, result):
        """result 为已校验的编码执行器产物；发布补丁并返回不透明附件元数据。"""
        if (not isinstance(result, dict) or not isinstance(result.get("text"), str)
                or not isinstance(result.get("device"), str) or not result["device"]
                or not isinstance(result.get("jobId"), str) or not result["jobId"]):
            raise RuntimeError("编码执行器回执无效")
        patch = result.get("patch")
        if patch is not None and not isinstance(patch, bytes):
            raise RuntimeError("编码补丁格式无效")
        if patch is not None and len(patch) > self.MAX_PATCH:
            raise ValueError("编码补丁超过 2 MiB")
        key = self.files.receive(io.BytesIO(patch), len(patch), ".patch") if patch else None
        return {"ok": True, "text": result["text"], "device": result["device"],
                "jobId": result["jobId"], "patchId": key,
                "patchBytes": len(patch) if patch else 0,
                "patchSha256": hashlib.sha256(patch).hexdigest() if patch else None}
