"""功能：测试天气服务的 HTTP 上游。注册参数：requests 记录本机测试请求路径。"""

import json
import time
from http.server import BaseHTTPRequestHandler


class WeatherFixtureHandler(BaseHTTPRequestHandler):
    """可记录转发路径并模拟慢上游的假天气服务。"""

    def __init__(self, *args, requests, **kwargs):
        """requests 为测试记录，保存本次请求路径。"""
        self.requests = requests
        super().__init__(*args, **kwargs)

    def do_GET(self):
        """无参数；返回已知数据，搜索 timeout 时制造响应超时。"""
        self.requests.append(self.path)
        if "name=timeout" in self.path:
            time.sleep(0.5)
            return
        if self.path.startswith("/v1/forecast?"):
            result = {"latitude": 30.2, "current": {"temperature_2m": 8, "weather_code": 0},
                      "daily": {"temperature_2m_min": [5], "temperature_2m_max": [13]}}
        else:
            result = {"results": [{"name": "杭州", "admin1": "浙江", "latitude": 30.2, "longitude": 120.1}]}
        data = json.dumps(result, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        """fmt/args 为测试服务器访问日志，无需输出。"""
