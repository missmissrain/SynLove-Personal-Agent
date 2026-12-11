"""功能：验证主动状态采集保留 Facts 在线三态语义。

注册参数：无；使用内存路由和探针，不连接终端、摄像头或定位服务。
"""
import tempfile
import unittest
from pathlib import Path

from presenceState.StateCollector import StateCollector


class _Routes:
    """提供最小状态快照的测试路由。"""

    def __init__(self, devices):
        """devices 为带有在线字段的登记快照。"""
        self.devices = devices

    def read_snapshot(self):
        """无参数；返回 StateCollector 所需的配置、设备和状态。"""
        return {}, [], self.devices, {}, {}


class StateCollectorTests(unittest.TestCase):
    """未知在线状态不能被误报为离线。"""

    def test_online_keeps_true_false_and_unknown(self):
        """无参数；True、False、None 和缺失值均保持可区分。"""
        with tempfile.TemporaryDirectory() as folder:
            rows = StateCollector(Path(folder), _Routes([
                {"id": "up", "online": True},
                {"id": "down", "online": False},
                {"id": "unknown", "online": None},
                {"id": "missing"},
            ])).collect(now=0)["devices"]
        self.assertEqual({row["id"]: row["online"] for row in rows},
                         {"up": True, "down": False, "unknown": None, "missing": None})


if __name__ == "__main__":
    unittest.main()
