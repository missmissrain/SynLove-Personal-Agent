"""功能：验证 QQ 出站客户端按项目根读取通道登记。

实现：注入 ServiceCatalog 替身，不连接真实 QQ 服务。
注册参数：无。
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class QqDeliveryRootTests(unittest.TestCase):
    """QQ 出站根目录回归。"""

    def test_explicit_root_is_passed_to_catalog(self):
        """验证显式 root 不丢失。"""
        from channels.QqDeliveryClient import QqDeliveryClient
        with tempfile.TemporaryDirectory() as temp, patch("channels.QqDeliveryClient.ServiceCatalog") as factory:
            factory.return_value.get_service.return_value = {"baseURL": "http://127.0.0.1:19005"}
            client = QqDeliveryClient("fixture", root=Path(temp))
            self.assertEqual(client.http.base, "http://127.0.0.1:19005")
            factory.assert_called_once_with(root=Path(temp))


if __name__ == "__main__":
    unittest.main()
