"""功能：验证主动服务在场运行时的装配、推理配置与监听刷新。
实现：注入模块替身验证唯一推理器绑定；不读取终端、不运行模型或采音。
注册参数：无；状态配置均使用临时目录。
"""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from proactive.PresenceRuntime import PresenceRuntime


class PresenceRuntimeTests(unittest.TestCase):
    """迁移后仍复用同一推理决策刷新监听。"""

    def test_owner_loads_config_and_binds_same_reasoner(self):
        """宿主读取原推理配置，监听提供者绑定同一StateMonitor而非第二套推断。"""
        with TemporaryDirectory() as root, \
                patch("proactive.PresenceRuntime.AudioRouteService") as routes, \
                patch("proactive.PresenceRuntime.StateMonitor") as monitor, \
                patch("proactive.PresenceRuntime.ListeningRouteService") as listening:
            path = Path(root) / "config/presenceReasoning.json"
            path.parent.mkdir()
            path.write_text(json.dumps({"intervalSeconds": 15}), encoding="utf-8")
            runtime = PresenceRuntime(root)
            monitor.assert_called_once_with(Path(root), routes.return_value, config={"intervalSeconds": 15})
            self.assertIs(listening.return_value.decision_provider, monitor.return_value.decision)
            routes.return_value.load_config.return_value = {"autoListeningMonitor": True}
            listening.return_value.handle_request.side_effect = lambda _body: runtime._stop.set()
            runtime.start()
            runtime._thread.join(3)
            self.assertFalse(runtime._thread.is_alive())
            monitor.return_value.start.assert_called_once_with()
            listening.return_value.handle_request.assert_called_once_with({"action": "refresh"})
            runtime.stop()
            monitor.return_value.stop.assert_called_once_with()

    def test_disabled_refresh_keeps_listener_untouched(self):
        """关闭自动监听刷新时不发送刷新命令，仍允许在场监控单独运行。"""
        with TemporaryDirectory() as root, \
                patch("proactive.PresenceRuntime.AudioRouteService") as routes, \
                patch("proactive.PresenceRuntime.StateMonitor"), \
                patch("proactive.PresenceRuntime.ListeningRouteService") as listening:
            runtime = PresenceRuntime(root, config={})
            routes.return_value.load_config.return_value = {"autoListeningMonitor": False}
            with patch.object(runtime._stop, "wait", side_effect=lambda _seconds: runtime._stop.set()):
                runtime._loop()
            listening.return_value.handle_request.assert_not_called()
