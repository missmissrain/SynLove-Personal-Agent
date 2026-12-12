"""迁移路径回归：验证独立启动的守护和修复脚本不再读取全局旧状态。
默认使用临时安装根和模拟环境，不连接平台、不调用修复器。
"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from kernel.registry.RuntimePaths import RuntimePaths


class RuntimePathsTests(unittest.TestCase):
    """测试路径、旧日志隔离及可选模型的健康判断。"""

    def test_installation_data_is_default(self):
        """未传环境变量时，数据必须归属于选定安装目录。"""
        with patch.dict(os.environ, {}, clear=True), tempfile.TemporaryDirectory() as tmp:
            paths = RuntimePaths(tmp)
            self.assertEqual(paths.home, Path(tmp) / "runtime/dsh")
            self.assertEqual(paths.state, paths.home / "weixin-state.db")

    def test_explicit_overrides_are_consistent(self):
        """外部显式数据目录和状态文件覆盖必须作用于所有读取方。"""
        with patch.dict(os.environ, {"DSH_HOME": "customHome", "DSH_WEIXIN_STATE_DB": "customState.db"}):
            paths = RuntimePaths("fixture")
            self.assertEqual(paths.sessions, Path("customHome/sessions"))
            self.assertEqual(paths.state, Path("customState.db"))

    def test_guard_ignores_poll_events_from_before_its_start(self):
        """旧运行日志中的静默不能让新实例刚启动就进入恢复流程。"""
        from tools import guardService as guard
        with patch.object(guard, "FactsClient") as facts, \
             patch.object(guard, "network_online", return_value=True), \
             patch.object(guard, "restart_stack") as restart:
            facts.return_value.channel.return_value = {"weixinStalledSince": guard.GUARD_STARTED_AT - 1}
            guard.check_channel_health()
            restart.assert_not_called()

    def test_cloud_chat_does_not_require_optional_gemma(self):
        """默认模型是云端时，不访问 Gemma 健康接口、不记为核心故障。"""
        from tools import guardService as guard
        with patch.object(guard, "service_catalog") as catalog, \
                patch("services.ModelHubGateway.ModelHubGateway") as gateway, \
                patch("kernel.transport.ServiceClient.ServiceClient") as client:
            catalog.return_value.get_service.return_value = {"provider": "gemma-local", "management": "managed",
                                                             "baseURL": "http://127.0.0.1:8810"}
            gateway.return_value.models.return_value = {"default": {"provider": "qwen", "model": "fixture"}}
            self.assertIsNone(guard.check_gemma_alive())
            client.assert_not_called()

    def test_unknown_model_config_does_not_restart_stack(self):
        """Models 暂不可用时保持未知状态，不把可选本地模型误判为整栈故障。"""
        from tools import guardService as guard
        with patch.object(guard, "service_catalog") as catalog, \
                patch("services.ModelHubGateway.ModelHubGateway") as gateway, \
                patch.object(guard, "restart_stack") as restart, patch.object(guard, "log"), \
                patch.object(guard, "_gemma_failures", 1):
            catalog.return_value.get_service.return_value = {"provider": "gemma-local", "management": "managed",
                                                             "baseURL": "http://127.0.0.1:8810"}
            gateway.return_value.models.side_effect = OSError("offline")
            guard.check_semantic_health({})
            guard.check_semantic_health({})
            self.assertIsNone(guard._health["gemma_ok"])
            self.assertEqual(guard._gemma_failures, 0)
            restart.assert_not_called()
