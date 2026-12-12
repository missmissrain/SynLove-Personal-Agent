"""插件与媒体能力探测。

功能：确认插件清单、音乐插件状态可读、队列字段完整；不主动播放音频。
注册参数：root 为仓库根，http 为 HttpProbe，settings 为配置。
默认参数：无。
"""

import json
import os

from verification.ProbeResult import ProbeResult
from verification.ProbeRunner import ProbeRunner
from kernel.registry.ServiceCatalog import ServiceCatalog


class PluginProbe:
    """插件服务与音乐媒体。"""

    def __init__(self, root, http, settings):
        """root 为仓库根；http 为 HttpProbe；settings 预留。"""
        self.root = root
        self.http = http
        self.settings = settings

    def run(self, only=""):
        """only 为可选领域或案例筛选；只执行命中的回调。"""
        return ProbeRunner.run([
            ('plugin-list', '媒体', self._plugins),
            ('plugin-music', '媒体', self._music_status)
        ], only)

    def _base(self):
        """无参数；读取插件服务的统一基地址并去掉结尾斜杠。"""
        return str(ServiceCatalog(root=self.root).get_service("plugins").get("baseURL") or "").rstrip("/")

    def _request(self, method, params=None):
        """method 为公共 MCP 方法；params 为工具参数，返回 HTTP 状态、协议回执与错误。"""
        cfg = ServiceCatalog(root=self.root).get_service("plugins")
        key = os.environ.get(cfg.get("apiKeyEnv") or "", "")
        headers = {"Authorization": "Bearer " + key} if key else None
        return self.http.post_json(self._base() + "/mcp", {
            "jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
            headers=headers, timeout=15)

    def _plugins(self):
        """无参数；通过公共 MCP 检查插件工具清单。"""
        status, data, error = self._request("tools/list")
        items = (data or {}).get("result", {}).get("tools", []) if isinstance(data, dict) else []
        ok = status == 200 and bool(items) and "error" not in data
        names = [item.get("name") for item in items if isinstance(item, dict)]
        return ProbeResult("plugin-list", "插件清单", ok, "插件：%s" % names[:6],
                           {"status": status, "names": names, "error": error}, category="媒体")

    def _music_status(self):
        """无参数；经公共 MCP 检查音乐状态与队列字段。"""
        status, data, error = self._request("tools/call", {"name": "music_status", "arguments": {}})
        result = (data or {}).get("result", {}) if isinstance(data, dict) else {}
        try:
            value = json.loads(result["content"][0]["text"])
        except (KeyError, IndexError, TypeError, ValueError):
            value = {}
        keys = ("playing", "paused", "queue", "target", "position")
        ok = status == 200 and not result.get("isError") and all(key in value for key in keys)
        detail = "playing=%s queue=%s target=%s position=%s" % (
            value.get("playing"), value.get("queue"), value.get("target"), value.get("position"))
        return ProbeResult("plugin-music", "音乐状态与队列", ok, detail,
                           {"status": status, "value": json.dumps(value, ensure_ascii=False)[:220]},
                           category="媒体")
