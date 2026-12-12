"""功能：维护与技能复盘对编码插件的公开 HTTP 客户端。
实现：经 ServiceCatalog 插件地址提交任务，按附件 ID 下载并验证补丁摘要。
注册参数：root 为项目根；单次请求默认 240 秒，补丁最大 2 MiB。
"""
import hashlib
import time
from pathlib import Path

from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.HttpJson import JsonHttpClient
from kernel.transport.McpHttpClient import McpHttpClient
from kernel.security.ServiceCredential import ServiceCredential


class CodingTaskClient:
    """只持有插件 HTTP 协议，不装配编码执行器或读取终端库。"""

    def __init__(self, root):
        """root 为项目根；从统一服务目录读取插件地址与鉴权。"""
        self.root = Path(root).resolve()
        cfg = ServiceCatalog(root=self.root).get_service("plugins")
        self.http = JsonHttpClient(cfg["baseURL"], token=ServiceCredential.resolve_key(cfg),
                                   timeout=240, limit=2 * 1024 * 1024 + 4096)
        self.mcp = McpHttpClient(cfg["baseURL"].rstrip("/") + "/mcp",
                                 token=ServiceCredential.resolve_key(cfg), timeout=240)

    def execute_task(self, settings, prompt, work=None, timeout=None, purpose="skillReview"):
        """settings/prompt/work/timeout 为任务参数；提交一次并查询原任务直至完成，再领产物。"""
        started = self.start_task(settings, prompt, work, timeout, purpose)
        job_id = started["jobId"]
        deadline = time.monotonic() + int(timeout or settings.get("timeoutSec") or 900) + 120
        while True:
            status = self.status_task(settings, job_id, purpose)
            if status["state"] == "done":
                return self.result_task(settings, job_id, purpose)
            if status["state"] in ("failed", "cancelled"):
                raise RuntimeError("编码任务失败 jobId=%s：%s" % (job_id, status.get("error") or status["state"]))
            if time.monotonic() >= deadline:
                raise RuntimeError("编码任务结果待确认，保留 jobId=" + job_id)
            time.sleep(2)

    def start_task(self, settings, prompt, work=None, timeout=None, purpose="skillReview"):
        """settings/prompt/work/timeout/purpose 为任务参数；返回持久任务 ID，不等待执行完成。"""
        value = self._call({"operation": "start", "purpose": purpose, "settings": settings,
                            "prompt": prompt, "work": str(work) if work is not None else None,
                            "timeoutSec": timeout})
        if value.get("ok") is not True or not isinstance(value.get("jobId"), str):
            raise RuntimeError("编码任务启动回执无效")
        return value

    def status_task(self, settings, job_id, purpose="skillReview"):
        """settings/job_id/purpose 为任务查询参数；返回原设备上的持久状态。"""
        value = self._call({"operation": "status", "purpose": purpose,
                            "settings": settings, "jobId": job_id})
        if value.get("ok") is not True or value.get("jobId") != job_id or not isinstance(value.get("state"), str):
            raise RuntimeError("编码任务状态回执无效")
        return value

    def cancel_task(self, settings, job_id, purpose="skillReview"):
        """settings/job_id/purpose 为原任务定位；请求原设备取消并返回真实回执。"""
        return self._call({"operation": "cancel", "purpose": purpose,
                           "settings": settings, "jobId": job_id})

    def result_task(self, settings, job_id, purpose="skillReview"):
        """settings/job_id/purpose 为已完成任务定位；领取并验证文本与补丁附件。"""
        value = self._call({"operation": "result", "purpose": purpose,
                            "settings": settings, "jobId": job_id})
        return self._receive_result(value)

    def _call(self, body):
        """body 为固定编码工具参数；拒绝 MCP 错误或缺失结构化回执。"""
        reply = self.mcp.call_tool("coding_dispatch", body)
        if reply.get("isError"):
            raise RuntimeError(next((item.get("text", "") for item in reply.get("content", [])
                                    if isinstance(item, dict)), "编码插件任务失败"))
        value = reply.get("structuredContent")
        if not isinstance(value, dict):
            raise RuntimeError("编码插件任务回执无效")
        return value

    def _receive_result(self, value):
        """value 为编码插件的结构化产物回执；验证附件长度与 SHA-256 后交付。"""
        if (value.get("ok") is not True or not isinstance(value.get("text"), str)
                or not isinstance(value.get("device"), str) or not value["device"]
                or not isinstance(value.get("jobId"), str) or not value["jobId"]):
            raise RuntimeError("编码插件任务回执无效")
        patch = None
        key = value.get("patchId")
        if key is None and (value.get("patchBytes") != 0 or value.get("patchSha256") is not None):
            raise RuntimeError("编码补丁附件元数据无效")
        if key is not None:
            if not isinstance(key, str) or not isinstance(value.get("patchBytes"), int) or \
                    not 0 < value["patchBytes"] <= 2 * 1024 * 1024 or \
                    not isinstance(value.get("patchSha256"), str) or len(value["patchSha256"]) != 64:
                raise RuntimeError("编码补丁附件元数据无效")
            patch = self.http.request_bytes("GET", "/v1/files/" + key,
                                            limit=value["patchBytes"])
            if len(patch) != value["patchBytes"] or hashlib.sha256(patch).hexdigest() != value.get("patchSha256"):
                raise RuntimeError("编码补丁附件校验失败")
        return {"text": value["text"], "patch": patch,
                "device": value["device"], "jobId": value["jobId"]}
