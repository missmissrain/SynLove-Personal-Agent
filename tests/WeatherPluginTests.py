"""功能：经真实回环 HTTP 验证天气插件，使用临时配置及本机假天气上游。"""

import json
import shutil
import tempfile
import threading
import time
import unittest
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError

from kernel.transport.HttpJson import JsonHttpClient
from pluginService.service.PluginService import PluginService


from WeatherFixtureHandler import WeatherFixtureHandler


class WeatherPluginTests(unittest.TestCase):
    """验证兼容 HTTP 和公共 MCP 的真实入口。"""

    def test_weather_http_mcp_validation_and_timeout(self):
        """无参数；测试经纬度缩精度、城市查询、拒绝无效参数和超时回执。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = Path(__file__).resolve().parents[1] / "pluginService/plugins/weather"
            shutil.copytree(source, root / "pluginService/plugins/weather")
            requests = []
            upstream = ThreadingHTTPServer(("127.0.0.1", 0), partial(WeatherFixtureHandler, requests=requests))
            thread = threading.Thread(target=upstream.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{upstream.server_port}"
            config = root / "pluginService/plugins/weather/config/Weather.json"
            config.write_text(json.dumps({"forecast": base, "search": base, "timeoutSeconds": .2}), encoding="utf-8")
            service = PluginService(root, port=0)
            service_thread = threading.Thread(target=service.serve_forever, daemon=True)
            service_thread.start()
            try:
                deadline = time.monotonic() + 5
                while service.server is None and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertIsNotNone(service.server)
                client = JsonHttpClient(f"http://127.0.0.1:{service.server.server_port}", token=None)
                forecast = client.request_json("GET", "/weather/v1/forecast?latitude=30.23456&longitude=120.1002")
                self.assertEqual(forecast["current"], {"temperature_2m": 8, "weather_code": 0})
                self.assertNotIn("latitude", forecast)
                self.assertIn("latitude=30.235&longitude=120.1", requests[0])
                reply = client.request_json("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": "weather_search", "arguments": {"name": "杭州"}}})
                self.assertEqual(json.loads(reply["result"]["content"][0]["text"])["results"][0]["name"], "杭州")
                for path, status in (("/weather/v1/forecast?latitude=nan&longitude=120", 400),
                                     ("/geocode/v1/search?name=a&name=b", 400),
                                     ("/geocode/v1/search?name=timeout", 502)):
                    with self.assertRaises(HTTPError) as caught:
                        client.request_json("GET", path)
                    self.assertEqual(caught.exception.code, status)
                    caught.exception.close()
                self.assertEqual(len(requests), 3)
            finally:
                if service.server:
                    service.server.shutdown()
                    service.server.server_close()
                service_thread.join(5)
                upstream.shutdown()
                upstream.server_close()
                thread.join(5)
