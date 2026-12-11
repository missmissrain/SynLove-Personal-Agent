"""功能：验证运维工具创建 FactsClient 时使用项目根目录。

实现：替换客户端工厂并调用各工具的最小真实入口，不连接 Facts 服务。
注册参数：无。
"""

import unittest
from pathlib import Path
from unittest.mock import patch


class FactsToolRootCallersTests(unittest.TestCase):
    """运维工具事实客户端根目录回归测试。"""

    def test_read_only_tools_pass_root(self):
        """验证入站审计和状态检查读取所属项目配置。"""
        from tools import inboundAudit, check_state
        root = Path(inboundAudit.ROOT)
        client = inboundAudit.FactsClient.return_value if hasattr(inboundAudit.FactsClient, "return_value") else None
        with patch.object(inboundAudit, "FactsClient") as audit_factory:
            audit_factory.return_value.inbound_audit.return_value = {
                "summary": {"total": 0, "status": {}, "oldest": None,
                             "newest": None, "failures": []},
                "gaps": [],
            }
            with patch.object(inboundAudit, "print_report"):
                self.assertEqual(inboundAudit.main(["--hours", "1"]), 0)
            audit_factory.assert_called_once_with(root=root)
        with patch.object(check_state, "FactsClient") as state_factory:
            state_factory.return_value.weixin_status.return_value = {
                "schemaVersion": 1, "queue": [], "recent": [], "delivery": {},
                "latestDelivery": None, "lease": None, "memory": {},
            }
            with patch.object(check_state, "MemoryClient") as memory:
                memory.return_value.call.side_effect = [
                    {"days": []}, {"nodes": [], "edges": []}
                ]
                self.assertEqual(check_state.main(), 0)
                memory.assert_called_once_with(root=Path(check_state.__file__).resolve().parents[1])
            state_factory.assert_called_once_with(root=Path(check_state.__file__).resolve().parents[1])

    def test_maintenance_tools_pass_root(self):
        """验证恢复、守护和重置工具的 Facts 维护入口携带根目录。"""
        from tools import guardService, recoverLinks, reset_weixin_state
        with patch.object(guardService, "FactsClient") as guard_factory:
            guard_factory.return_value.channel.return_value = {}
            with patch.object(guardService, "network_online", return_value=True):
                guardService.check_channel_health()
            guard_factory.return_value.maintain_weixin.assert_not_called()
            guard_factory.assert_called_once_with(root=guardService.ROOT)
        with patch.object(recoverLinks, "FactsClient") as recover_factory:
            recover_factory.return_value.maintain_weixin.return_value = {}
            worker = object.__new__(recoverLinks.linkRecovery)
            worker.hard = False
            worker.dry_run = True
            worker.reset_state_db()
            recover_factory.assert_called_once_with(root=recoverLinks.ROOT)
        with patch.object(reset_weixin_state, "FactsClient") as reset_factory:
            reset_factory.return_value.maintain_weixin.return_value = {}
            self.assertEqual(reset_weixin_state.main(["--dry-run"]), 0)
            reset_factory.assert_called_once_with(root=reset_weixin_state.ROOT)


if __name__ == "__main__":
    unittest.main()
