"""功能：验证预演使用推断通过所属项目根读取 Facts。

实现：注入 facts_client 替身，检查在线设备查询携带 root。
注册参数：无。
"""

import unittest
from pathlib import Path
from unittest.mock import patch

from rehearsal.UsageInference import UsageInference


class UsageInferenceFactsRootTests(unittest.TestCase):
    """预演设备事实根目录回归测试。"""

    def test_online_devices_passes_project_root(self):
        """验证 Facts 客户端收到 UsageInference 的项目根。"""
        with patch("rehearsal.UsageInference.facts_client") as factory:
            factory.return_value.devices.return_value = {
                "devices": [{"id": "pc", "online": True}]}
            result = UsageInference(Path("fixture-root"), {}).online_devices()
            self.assertEqual(result, {"pc"})
            factory.assert_called_once_with(root=Path("fixture-root"))


if __name__ == "__main__":
    unittest.main()
