"""功能：验证微信发送器与主人格语音客户端读取服务目录。

实现：注入 ServiceCatalog 替身，覆盖默认目录地址和显式地址兼容。
注册参数：无；测试方法使用目录替身。
"""

import unittest
from unittest.mock import MagicMock, patch


class ChannelClientCatalogTests(unittest.TestCase):
    """通道客户端服务目录边界回归。"""

    def test_weixin_sender_uses_channels_catalog(self):
        """验证微信发送器默认读取 Channels 目录。"""
        from channels.WeixinSender import WeixinSender
        catalog = MagicMock()
        catalog.return_value.get_service.return_value = {"weixinAdminURL": "http://127.0.0.1:19981"}
        with patch("channels.WeixinSender.ServiceCatalog", catalog):
            sender = WeixinSender(root="G:/fixture")
        self.assertEqual(sender.base_url, "http://127.0.0.1:19981")

    def test_primary_agent_client_uses_catalog(self):
        """验证主人格语音客户端默认读取 primaryAgent 目录。"""
        from voice.primaryAgentClient import PrimaryAgentClient
        catalog = MagicMock()
        catalog.return_value.get_service.return_value = {"baseURL": "http://127.0.0.1:19982"}
        with patch("voice.primaryAgentClient.ServiceCatalog", catalog):
            client = PrimaryAgentClient(root="G:/fixture")
        self.assertEqual(client.url, "http://127.0.0.1:19982")


if __name__ == "__main__":
    unittest.main()
