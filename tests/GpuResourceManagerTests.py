"""功能：验证 GPU 资源门面只通过公共进程层探测并正确等待。
实现：注入假的 ProcessManager 与时钟，不访问真实显卡或启动模型。
注册参数：无。
"""

import unittest
from unittest.mock import Mock

from services.GpuResourceManager import GpuResourceManager


class GpuResourceManagerTests(unittest.TestCase):
    """GPU 显存探测和等待契约。"""

    def test_free_mb_uses_process_manager(self):
        """nvidia-smi 必须经公共 ProcessManager 执行并解析空闲显存。"""
        manager = Mock()
        manager.run.return_value = Mock(stdout="1200,8192\n")
        resource = GpuResourceManager(".", manager)
        self.assertEqual(resource.free_mb(), 6992)
        manager.run.assert_called_once()

    def test_wait_releases_when_memory_becomes_available(self):
        """显存不足后恢复时返回 True，且不重复实现探测命令。"""
        manager = Mock()
        manager.run.side_effect = [Mock(stdout="7000,8192\n"), Mock(stdout="1000,8192\n")]
        resource = GpuResourceManager(".", manager)
        slept = []
        self.assertTrue(resource.wait_for_free(5000, 5, poll_s=1,
                                               sleep_fn=lambda value: slept.append(value),
                                               print_fn=lambda *_: None))
        self.assertEqual(len(slept), 1)


if __name__ == "__main__":
    unittest.main()
