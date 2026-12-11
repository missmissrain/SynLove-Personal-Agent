"""功能：验证旧新闻/视频命令参数仍通过统一插件 MCP 桥接执行。"""
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


class ServiceCliTests(unittest.TestCase):
    """命令行只负责解析参数，不再启动旧业务服务。"""

    def test_digest_cli_uses_plugin_bridge_and_alias(self):
        """argv 为新闻命令参数；确认 dry-run/limit 传入统一桥接器。"""
        from microServices.ServiceCli import ServiceCli
        bridge = Mock()
        bridge.handle.return_value = {"result": {"content": [{"type": "text", "text": "ok"}]}}
        with patch("microServices.ServiceCli.PluginMcpBridge", return_value=bridge):
            self.assertEqual(ServiceCli("digest", Path("." )).run(["--dry-run", "--limit", "3"]), 0)
        request = bridge.handle.call_args.args[0]
        self.assertEqual(request["params"]["name"], "digest_run")
        self.assertEqual(request["params"]["arguments"], {"dry_run": True, "limit": 3})

    def test_video_cli_uses_plugin_bridge(self):
        """argv 为视频文件和抽帧参数；确认请求不再经过 ServiceMcpBridge。"""
        from microServices.ServiceCli import ServiceCli
        bridge = Mock()
        bridge.handle.return_value = {"result": {"content": []}}
        with patch("microServices.ServiceCli.PluginMcpBridge", return_value=bridge):
            self.assertEqual(ServiceCli("video", Path("." )).run(
                ["--file", "artifact:clip", "--frames", "4", "--language", "zh"]), 0)
        args = bridge.handle.call_args.args[0]["params"]["arguments"]
        self.assertEqual(args, {"pathOrUrl": "artifact:clip", "frames": 4, "language": "zh"})

    def test_reminder_loop_does_not_start_second_scheduler(self):
        """--loop 为历史兼容参数；只提示由主动服务调度，不创建轮询器。"""
        from microServices.ServiceCli import ServiceCli
        with patch("microServices.ServiceCli.PluginMcpBridge") as bridge:
            self.assertEqual(ServiceCli("reminders", Path("." )).run(["--loop"]), 0)
            bridge.assert_not_called()


if __name__ == "__main__":
    unittest.main()
