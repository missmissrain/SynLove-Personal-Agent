"""功能：按城市搜索与位置查询当前天气和当天范围。
实现：限制坐标和搜索长度，通过统一 HTTP 层调用配置中的上游服务。
注册参数：root 为项目根；clients 可注入临时 HTTP 客户端；默认超时 8 秒。
"""

import json
import math
from pathlib import Path

from kernel.transport.HttpJson import JsonHttpClient, query_path


class Plugin:
    """天气查询插件，向调用方返回兼容 Open-Meteo 的有限字段。"""

    def __init__(self, root=None, clients=None):
        """root 为项目根；clients 为 forecast/search 对应客户端的测试映射。"""
        folder = Path(root) / "pluginService/plugins/weather" if root else Path(__file__).parent
        config = json.loads((folder / "config/Weather.json").read_text(encoding="utf-8-sig"))
        timeout = config.get("timeoutSeconds", 8)
        self.clients = clients or {
            key: JsonHttpClient(base=config[key], token=None, timeout=timeout, limit=512 * 1024)
            for key in ("forecast", "search")
        }

    def capabilities(self):
        """无参数；返回天气查询能力。"""
        return ["weather"]

    def handle(self, action, args):
        """action 为 forecast 或 search；args 为经纬度或城市名。"""
        if action == "forecast":
            return self.forecast(args)
        if action == "search":
            return self.search(args)
        raise ValueError("未知天气动作：" + str(action))

    def forecast(self, args):
        """args 含 latitude、longitude；返回当前温度、天气码及当天高低温。"""
        lat, lon = args.get("latitude"), args.get("longitude")
        for value, cap in ((lat, 90), (lon, 180)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not -cap <= value <= cap:
                raise ValueError("天气经纬度无效")
        fields = {"latitude": round(lat, 3), "longitude": round(lon, 3), "timezone": "auto",
                  "forecast_days": 1, "current": "temperature_2m,weather_code",
                  "daily": "temperature_2m_min,temperature_2m_max"}
        data = self.clients["forecast"].request_json("GET", query_path("/v1/forecast", fields))
        now, daily = data.get("current") or {}, data.get("daily") or {}
        low, high = daily.get("temperature_2m_min") or [], daily.get("temperature_2m_max") or []
        temp, code = now.get("temperature_2m"), now.get("weather_code")
        values = [temp, code, low[0] if low else None, high[0] if high else None]
        if not all(type(value) in (int, float) and math.isfinite(value) for value in values):
            raise RuntimeError("天气上游响应缺少有效的温度或天气代码")
        return {"current": {"temperature_2m": temp, "weather_code": code},
                "daily": {"temperature_2m_min": low[:1], "temperature_2m_max": high[:1]}}

    def search(self, args):
        """args 含 name；最多返回六个城市及其公开位置。"""
        name = args.get("name")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            raise ValueError("城市名必须为 1 至 80 个字符")
        data = self.clients["search"].request_json("GET", query_path("/v1/search", {
            "name": name.strip(), "count": 6, "language": "zh", "format": "json"}))
        keys = ("name", "admin1", "country", "latitude", "longitude")
        return {"results": [{key: row[key] for key in keys if key in row}
                            for row in (data.get("results") or [])[:6] if isinstance(row, dict)]}
