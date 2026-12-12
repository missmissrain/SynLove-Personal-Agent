"""功能：提供插件服务的天气 GET 兼容路由。
实现：解析旧终端查询字段，经公共 MCP 调用 weather 插件，不读取其私有实现。
注册参数：mcp 为公共协议实例；仅接受 forecast 和 search 两条固定路径。
"""

import json
from kernel.transport.HttpJson import query_fields


class WeatherHttp:
    """只为已发布的两个天气路径提供兼容。"""

    FORECAST = "/weather/v1/forecast"
    SEARCH = "/geocode/v1/search"

    def __init__(self, mcp):
        """mcp 为插件公共协议实例，负责清单与参数校验。"""
        self.mcp = mcp

    def handle(self, path, query):
        """path 为兼容端点，query 为查询串；返回 HTTP 状态和 JSON 数据。"""
        try:
            fields = query_fields(query)
            if path == self.FORECAST:
                tool = "weather_forecast"
                args = {key: float(fields[key]) for key in ("latitude", "longitude")}
                if not (-90 <= args["latitude"] <= 90 and -180 <= args["longitude"] <= 180):
                    raise ValueError("天气经纬度无效")
            else:
                tool = "weather_search"
                args = {"name": fields["name"]}
        except (ValueError, KeyError):
            return 400, {"error": "天气查询参数无效"}
        reply = self.mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                 "params": {"name": tool, "arguments": args}}, allowed_plugin="weather")
        if "error" in reply:
            return 400, {"error": "天气查询参数无效或能力未启用"}
        result = reply["result"]
        if result.get("isError"):
            return 502, {"error": "天气服务暂不可用"}
        return 200, json.loads(result["content"][0]["text"])
