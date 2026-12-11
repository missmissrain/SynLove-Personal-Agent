"""功能：验证统一插件服务的实际 HTTP 进程入口、健康协议和 MCP 目录。
实现：使用随机回环端口启动真实 PluginService，不调用外部模型、通知或设备。
注册参数：无；测试结束会通过统一 shutdown 请求关闭本实例。
"""
import threading
import time
import unittest
from pathlib import Path

from kernel.transport.HttpJson import JsonHttpClient
from pluginService.service.PluginService import PluginService


class PluginServiceRuntimeTests(unittest.TestCase):
    """统一服务壳必须能被健康探针和 MCP 客户端识别。"""

    def test_real_http_health_mcp_and_shutdown(self):
        """无参数；验证健康协议、工具发现和受控停止均通过同一个服务实例。"""
        root = Path(__file__).resolve().parents[1]
        service = PluginService(root, port=0)
        thread = threading.Thread(target=service.serve_forever, daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if service.server:
                    break
                time.sleep(0.01)
            self.assertIsNotNone(service.server)
            client = JsonHttpClient("http://127.0.0.1:%d" % service.server.server_port)
            health = client.request_json("GET", "/health")
            self.assertEqual(health["service"], "plugins")
            self.assertEqual(health["protocol"], 1)
            result = client.request_json("POST", "/mcp", {
                "jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
            self.assertIn("result", result)
            self.assertTrue(result["result"]["tools"])
            self.assertTrue(client.request_json("POST", "/shutdown", {})["ok"])
        finally:
            if service.server:
                service.server.shutdown()
                service.server.server_close()
            thread.join(5)


if __name__ == "__main__":
    unittest.main()
