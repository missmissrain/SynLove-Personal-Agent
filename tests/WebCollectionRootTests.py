"""功能：验证网页采集摘要使用所属项目根的模型目录。

实现：替换网页渲染和模型客户端，不访问网络或模型服务。
注册参数：无。
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class WebCollectionRootTests(unittest.TestCase):
    """网页采集模型目录根目录回归。"""

    def test_summary_catalog_receives_root(self):
        """验证摘要调用读取 WebCollection 的 root。"""
        from pluginService.plugins.crawler.WebCollection import WebCollection
        with tempfile.TemporaryDirectory() as temp, patch("kernel.registry.ServiceCatalog.ServiceCatalog") as catalog, \
                patch("services.ModelHub.ModelHub") as hub:
            catalog.return_value.get_service.return_value = {"baseURL": "http://127.0.0.1:19080", "model": "fixture"}
            hub.return_value.client.return_value.chat.return_value = {"choices": [{"message": {"content": "摘要"}}]}
            obj = WebCollection(Path(temp))
            with patch.object(obj, "render_page", return_value=("标题", "正文", [])):
                self.assertIn("摘要", obj.collect("https://example.com"))
            catalog.assert_called_once_with(root=Path(temp))
            hub.return_value.client.assert_called_once_with("llm")


if __name__ == "__main__":
    unittest.main()
