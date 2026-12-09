"""功能：验证视频视觉描述不保留独立 Gemma endpoint。

实现：读取视频插件配置并替换 ModelHub 客户端，确认地址只经统一模型服务入口。
注册参数：无；测试方法不启动模型服务。
"""

import json
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


class VideoModelCatalogTests(unittest.TestCase):
    """视频插件模型地址边界回归。"""

    def test_video_config_has_no_duplicate_gemma_endpoint(self):
        """验证视频配置不再维护 8080 endpoint。"""
        path = Path(__file__).resolve().parents[1] / "pluginService/plugins/video/config/videoDigest.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertNotIn("endpoint", data.get("gemma", {}))
        self.assertNotIn("port", data.get("whisper", {}))

    def test_vision_describer_uses_model_hub_client(self):
        """验证视觉描述器从 ModelHub 获取客户端和模型。"""
        from pluginService.plugins.video.steps.VisionDescriber import VisionDescriber
        hub = MagicMock()
        hub.return_value.client.return_value.config = {"model": "fixture-model"}
        with patch("pluginService.plugins.video.steps.VisionDescriber.ModelHub", hub):
            describer = VisionDescriber({"endpoint": "http://127.0.0.1:8080/v1"})
        self.assertEqual(describer.model, "fixture-model")
        hub.return_value.client.assert_called_once_with("llm")


if __name__ == "__main__":
    unittest.main()
