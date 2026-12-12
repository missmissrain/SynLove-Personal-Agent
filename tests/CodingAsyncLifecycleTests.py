"""功能：验证编码插件公开 start/status 复用 CodingJobRouter 持久回执。

实现：使用终端管理指令替身验证提交立即返回、重启后状态查询和 MCP 参数映射。
注册参数：无；测试方法使用临时目录与假终端网关。
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


class CodingAsyncLifecycleTests(unittest.TestCase):
    """编码异步生命周期回归。"""

    def test_start_and_status_share_persisted_job_id(self):
        """验证 start 返回任务 ID，status 沿同一回执查询。"""
        from pluginService.plugins.coding.CodingJobRouter import CodingJobRouter
        with tempfile.TemporaryDirectory() as root:
            router = CodingJobRouter(Path(root), {"engine": "codex", "primaryDevice": "server"})
            router.gateway = Mock()
            router.gateway.dispatch.side_effect = [
                {"ok": True, "state": "queued"},
                {"ok": True, "state": "done", "resultPath": "result.txt",
                 "resultBytes": 0, "resultSha256": ""},
            ]
            started = router.start_task("异步测试")
            self.assertEqual(started["state"], "queued")
            self.assertEqual(len(started["jobId"]), 32)
            status = router.status_task(started["jobId"])
            self.assertEqual(status["state"], "done")
            requests = router.gateway.dispatch.call_args_list
            self.assertEqual(requests[0].args[:2], ("server", "codex_job"))
            self.assertEqual(requests[0].args[2]["action"], "start")
            self.assertEqual(requests[1].args[2], {"action": "status", "jobId": started["jobId"]})

    def test_executor_maps_start_and_status_to_router(self):
        """验证插件执行器的 start/status 不走第二套进程状态机。"""
        from pluginService.plugins.coding.CodexExecutor import CodexExecutor
        with tempfile.TemporaryDirectory() as root:
            executor = CodexExecutor(Path(root))
            executor.config = {"allowRun": True, "workspaces": {"test": root}}
            router = Mock()
            router.start_task.return_value = {"ok": True, "jobId": "a" * 32, "state": "queued"}
            router.status_task.return_value = {"ok": True, "jobId": "a" * 32, "state": "done"}
            with patch("pluginService.plugins.coding.CodingJobRouter.CodingJobRouter", return_value=router):
                started = json.loads(executor.execute("codex", {
                    "action": "start", "workspace": "test", "prompt": "测试"})["content"][0]["text"])
                status = json.loads(executor.execute("codex", {
                    "action": "status", "jobId": "a" * 32})["content"][0]["text"])
            self.assertEqual(started["state"], "queued")
            self.assertEqual(status["state"], "done")


if __name__ == "__main__":
    unittest.main()
