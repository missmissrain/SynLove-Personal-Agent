"""功能：核查出站 Node 的共享进程所有权与能力隔离。
实现：临时配置和受管进程替身覆盖能力拒绝、关闭及崩溃退避；不连接 Hub。
注册参数：无；所有文件位于临时目录。
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from kernel.process.ManagedRelayNode import ManagedRelayNode


class ManagedRelayNodeTests(unittest.TestCase):
    """不同服务只注册自己拥有的能力，停止只作用于本进程身份。"""

    def make_files(self, root, name):
        """root 为临时根；name 为能力名；返回存在的 Node 入口与私有配置路径。"""
        entry = root / "relayNode/dist/tools/startNode.js"
        entry.parent.mkdir(parents=True)
        entry.write_text("", encoding="utf-8")
        config = root / "node.json"
        config.write_text(json.dumps({"capabilities": [{"name": name}],
                                      "workers": {name: {"mode": "synlove-plugin"}}}), encoding="utf-8")
        return entry, config

    def test_rejects_foreign_capability_before_start(self):
        """无参数；TerminalRelay 不会注册 Models 或退役日程能力。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            entry, config = self.make_files(root, "scheduler")
            with patch("kernel.process.ManagedRelayNode.shutil.which", return_value="node"):
                with self.assertRaisesRegex(ValueError, "服务不拥有"):
                    ManagedRelayNode(root, entry, config, "business-outbound-node", {"webCollection", "video"})

    def test_rejects_legacy_business_worker_mode(self):
        """无参数；旧业务 Worker 不能借插件能力名继续访问旧业务端口。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            entry, config = self.make_files(root, "webCollection")
            value = json.loads(config.read_text(encoding="utf-8"))
            value["workers"]["webCollection"]["mode"] = "synlove-business"
            config.write_text(json.dumps(value), encoding="utf-8")
            with patch("kernel.process.ManagedRelayNode.shutil.which", return_value="node"):
                with self.assertRaisesRegex(ValueError, "worker 模式"):
                    ManagedRelayNode(root, entry, config, "business-outbound-node", {"webCollection"},
                                     modes={"webCollection": {"synlove-plugin"}})

    def test_owned_process_is_stopped_on_close(self):
        """无参数；关闭只回收调用方登记的 Node 身份。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            entry, config = self.make_files(root, "video")
            manager = Mock()
            manager.ensure.return_value = 123
            manager.status.return_value = {"running": True, "pid": 123}
            with patch("kernel.process.ManagedRelayNode.shutil.which", return_value="node"):
                with patch("kernel.process.ManagedRelayNode.ProcessManager", return_value=manager):
                    node = ManagedRelayNode(root, entry, config, "business-outbound-node", {"video"})
                    self.assertEqual(node.start(), 123)
                    node.close()
            manager.stop.assert_called_once_with("business-outbound-node", timeout=10, tree=True)

    def test_restart_wait_counts_same_exit_once(self):
        """无参数；同一退出进程的等待轮询不会提前耗尽恢复次数。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            entry, config = self.make_files(root, "video")
            manager = Mock()
            manager.ensure.return_value = 123
            manager.status.return_value = {"running": False, "pid": 123}
            with patch("kernel.process.ManagedRelayNode.shutil.which", return_value="node"):
                with patch("kernel.process.ManagedRelayNode.ProcessManager", return_value=manager):
                    with patch("kernel.process.ManagedRelayNode.time.monotonic", return_value=100):
                        node = ManagedRelayNode(root, entry, config, "business-outbound-node", {"video"})
                        node.start()
                        for _ in range(6):
                            node.maintain()
            self.assertEqual(node.failures, 1)
            manager.ensure.assert_called_once()


if __name__ == "__main__":
    unittest.main()
