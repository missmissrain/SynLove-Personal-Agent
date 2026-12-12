"""核心启动开关契约测试。

功能：检查单一写入者的值校验、既有配置保留和原子读回。
注册参数：测试使用临时项目根，不读取生产配置或启动任何服务。
"""

import tempfile
import unittest
from pathlib import Path

from coreService.CoreEnvSettings import CoreEnvSettings


class CoreEnvSettingsTests(unittest.TestCase):
    """验证控制台改走 Core 后的配置持久化边界。"""

    def test_save_preserves_other_startup_settings(self):
        """无传入参数；验证改一个开关时保留未知旧键和注释。"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config" / "console.env"
            path.parent.mkdir()
            path.write_text("# 用户设置\nCUSTOM_OPTION=keep\nDSH_WIRE_ZH=0\n", encoding="utf-8")
            settings = CoreEnvSettings(folder)
            self.assertTrue(settings.save({"key": "DSH_WIRE_ZH", "value": "1"})["ok"])
            self.assertEqual(settings.read()["DSH_WIRE_ZH"], "1")
            self.assertEqual(path.read_text(encoding="utf-8"),
                             "# 用户设置\nCUSTOM_OPTION=keep\nDSH_WIRE_ZH=1\n")

    def test_rejects_unregistered_or_multiline_values(self):
        """无传入参数；验证任意环境变量及多行注入均不能落盘。"""
        with tempfile.TemporaryDirectory() as folder:
            settings = CoreEnvSettings(folder)
            for body in ({"key": "PYTHONPATH", "value": "other"},
                         {"key": "DSH_WIRE_ZH", "value": "1\nOTHER=1"},
                         {"key": "DSH_GRAPH_CHUNK_CHARS", "value": "NaN"}):
                with self.assertRaises(ValueError):
                    settings.save(body)
            self.assertFalse(settings.path.exists())


if __name__ == "__main__":
    unittest.main()
