"""功能：验证事实宿主、启动脚本与只读探针共用服务目录。
实现：临时事实HTTP与真实入口装配；后台线程、守护和终端替身，不改计划任务。
注册参数：无。
"""
import importlib.util
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from facts.FactsService import FactsService
from kernel.registry.ServiceCatalog import ServiceCatalog
from verification.HttpProbe import HttpProbe
from verification.Probes.MemoryProbe import MemoryProbe


class FactsRuntimeCatalogTests(unittest.TestCase):
    """实际监听参数和探针目标不会再受到第二份登记覆盖。"""

    def test_weixin_path_follows_facts_then_legacy_managed_path(self):
        """Facts 显式路径优先，旧托管路径仍可读取，外部服务必须配置数据位置。"""
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"SYNLOVE_STATE_BASE_URL": ""}):
            root = Path(folder)
            path = root / "services.json"
            services = {"state": {"mode": "remote", "databasePath": "legacy.db"}}
            for expected, override in (("legacy.db", {}), ("facts.db", {"weixinDatabasePath": "facts.db"})):
                services["facts"] = override
                path.write_text(json.dumps({"version": 1, "services": services}), encoding="utf-8")
                self.assertEqual(ServiceCatalog(path, root=root).weixin_database_path(), root / expected)
            services["facts"] = {}
            services["state"]["management"] = "external"
            path.write_text(json.dumps({"version": 1, "services": services}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "weixinDatabasePath"):
                ServiceCatalog(path, root=root).weixin_database_path()

    def test_host_default_port_and_real_probe_follow_same_directory(self):
        """配置端口来自真实随机端口服务；探针三项实际HTTP可达，不访问图谱或时间线。"""
        from FactsCatalogTests import FactsCatalogTests
        fixture = FactsCatalogTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.fixture.service.watchdog = Mock()
        fixture.fixture.service.watchdog.snapshot.return_value = {'services': []}
        host = FactsService(fixture.fixture.root / 'owned')
        self.assertEqual(host.port, fixture.fixture.service.server.server_port)
        probe = MemoryProbe(fixture.fixture.root, HttpProbe(), {})
        result = probe._facts()
        self.assertTrue(result.ok, result.to_dict())
        self.assertEqual(set(result.evidence), {'capabilities', 'services', 'presence'})
        self.assertTrue(all(row['status'] == 200 for row in result.evidence.values()))

    def test_actual_entrypoint_ignores_legacy_facts_json(self):
        """真实main只取统一目录，旧facts.json即使另设端口也不能覆盖监听配置。"""
        script = Path(__file__).resolve().parents[1] / 'scripts/runFactsService.py'
        with TemporaryDirectory() as folder, patch('services.LogBus.bind'), \
                patch('services.LogBus.capture_stdio'), patch('services.LogBus.install_excepthook'):
            root = Path(folder)
            (root / 'config').mkdir()
            (root / 'config/facts.json').write_text('{"port": 1}', encoding='utf-8')
            path = root / 'services.json'
            path.write_text(json.dumps({'version': 1, 'services': {
                'facts': {'baseURL': 'http://127.0.0.1:23456/v1', 'management': 'managed'},
                'core': {'webURL': 'http://127.0.0.1:23080'},
                'channels': {'weixinAdminURL': 'http://127.0.0.1:23081'}}}), encoding='utf-8')
            legacy_db = root / "legacy-state.db"
            with patch.dict(os.environ, {'SYNLOVE_SERVICE_CONFIG': str(path),
                                         'DSH_WEIXIN_STATE_DB': str(legacy_db)}):
                spec = importlib.util.spec_from_file_location('FactsRuntimeEntrypointFixture', script)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                module.ROOT = root
                with patch.object(module, 'ServiceWatchdog') as watchdog, \
                        patch.object(module, 'DeviceFactStore'), patch.object(module, 'QqChannelFact'), \
                        patch.object(module, 'WeixinChannelFact') as weixin, patch.object(module, 'TerminalApiClient') as terminal, \
                        patch.object(module, 'ObservationRuntime') as observation, \
                        patch.object(module, 'FactsService') as service, patch.object(module.threading, 'Thread'):
                    module.main()
                    self.assertEqual(service.call_args.kwargs['port'], 23456)
                    self.assertEqual(service.call_args.kwargs['host'], '127.0.0.1')
                    repository = weixin.call_args.args[0]
                    self.assertEqual(repository.database.path, legacy_db)
                    self.assertIs(service.call_args.kwargs['channel_facts']['connections'].repository, repository)
                    service.return_value.serve_forever.assert_called_once_with()
                    observation.return_value.start.assert_called_once_with()
                    observation.return_value.close.assert_called_once_with()
                    terminal.assert_not_called()
                    watchdog.return_value.start.assert_called_once_with()

    def test_probe_invalid_directory_is_not_replaced_with_old_default(self):
        """目录损坏时探针显式失败，不再探测旧的8802默认端口。"""
        with TemporaryDirectory() as root:
            path = Path(root) / 'services.json'
            path.write_text('{invalid', encoding='utf-8')
            http = Mock()
            with patch.dict(os.environ, {'SYNLOVE_SERVICE_CONFIG': str(path)}), self.assertRaises(ValueError):
                MemoryProbe(root, http, {})._facts()
            http.get_json.assert_not_called()
