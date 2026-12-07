"""功能：验证事实客户端与QQ/微信实际调用统一服务目录，不自备地址。
实现：临时通道事实库、真实随机端口HTTP与隔离目录；非法配置不降级。
注册参数：无。
"""
import json
import os
import unittest
from unittest.mock import patch

from channels.ChannelRegistry import ChannelRegistry
from facts.FactsClient import FactsClient, facts_client


class FactsCatalogTests(unittest.TestCase):
    """地址、禁用和超时以目录为唯一默认，保留显式旧地址注入。"""

    def setUp(self):
        """无参数；启动临时Facts并将当前测试目录注入公共目录读取入口。"""
        from FactsChannelTests import FactsChannelTests
        self.fixture = FactsChannelTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.path = self.fixture.root / 'services.json'
        self.cfg = {'baseURL': 'http://127.0.0.1:%d/v1' % self.fixture.service.server.server_port,
                    'management': 'external', 'timeoutSeconds': 1.25}
        self.save()
        env = patch.dict(os.environ, {'SYNLOVE_SERVICE_CONFIG': str(self.path)})
        env.start()
        self.addCleanup(env.stop)
        cache = patch('facts.FactsClient._SHARED', {})
        cache.start()
        self.addCleanup(cache.stop)

    def save(self):
        """无参数；只写本测试的服务目录。"""
        self.path.write_text(json.dumps({'version': 1, 'services': {'facts': self.cfg}}), encoding='utf-8')

    def test_real_channel_callers_and_shared_factory_use_registered_facts(self):
        """默认QQ/微信调用真实随机端口，/v1不重复；共享工厂和写入仍走同一事实源。"""
        registry = ChannelRegistry(self.fixture.root / 'channels')
        value = registry.snapshot()
        self.assertEqual(value['errors'], {})
        self.assertEqual(value['channels']['qq']['outbox']['pending'], 1)
        self.assertEqual(value['channels']['weixin']['outbox']['pending'], 1)
        client = facts_client()
        self.assertIs(client, facts_client())
        self.assertEqual(client.transport.cfg['timeoutSeconds'], 1.25)
        client.write_listening({'target': 'fixture', 'state': 'stopped'})
        self.assertEqual(FactsClient().listening()['target'], 'fixture')
        self.assertFalse((self.fixture.root / 'channels/runtime').exists())

    def test_disabled_or_invalid_catalog_never_uses_default_address(self):
        """禁用目录使真实请求失败；损坏/缺失配置明确抛错，不尝试旧8802端口。"""
        self.cfg['management'] = 'disabled'
        self.save()
        with self.assertRaisesRegex(RuntimeError, '禁用'):
            FactsClient().listening()
        self.path.write_text('{invalid', encoding='utf-8')
        with self.assertRaises(ValueError):
            FactsClient()
        self.path.unlink()
        with self.assertRaises(FileNotFoundError):
            FactsClient()

    def test_explicit_legacy_endpoint_and_timeout_remain_supported(self):
        """显式测试地址不依赖缺失目录，调用旧参数仍读取真实Facts。"""
        self.path.unlink()
        client = FactsClient(self.cfg['baseURL'].removesuffix('/v1'), timeout=2)
        self.assertEqual(client.transport.cfg['timeoutSeconds'], 2)
        self.assertEqual(client.channel('qq')['outbox']['pending'], 1)
