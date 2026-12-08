"""插件与媒体能力探测。

功能：确认插件清单、音乐插件状态可读、队列字段完整；不主动播放音频。
注册参数：root 为仓库根，http 为 HttpProbe，settings 为配置。
默认参数：无。
"""

import json

from verification.ProbeResult import ProbeResult
from kernel.registry.ServiceCatalog import ServiceCatalog


class PluginProbe:
    """插件服务与音乐媒体。"""

    def __init__(self, root, http, settings):
        """root 为仓库根；http 为 HttpProbe；settings 预留。"""
        self.root = root
        self.http = http
        self.settings = settings

    def run(self):
        """无参数；返回插件类 ProbeResult 列表。"""
        return [self._plugins(), self._music_status()]

    def _base(self):
        """无参数；读取插件服务的统一基地址并去掉结尾斜杠。"""
        return str(ServiceCatalog(root=self.root).get_service("plugins").get("baseURL") or "").rstrip("/")

    def _plugins(self):
        """无参数；检查插件清单接口。"""
        status, data, error = self.http.get_json(self._base() + "/v1/plugins", timeout=8)
        items = data if isinstance(data, list) else (data or {}).get("value") or (data or {}).get("plugins")
        ok = status == 200 and bool(items)
        names = []
        for item in items or []:
            names.append(item.get("name") if isinstance(item, dict) else str(item))
        return ProbeResult("plugin-list", "插件清单", ok, "插件：%s" % names[:6],
                           {"status": status, "names": names, "error": error}, category="媒体")

    def _music_status(self):
        """无参数；检查音乐插件状态与队列字段。"""
        status, data, error = self.http.post_json(self._base() + "/v1/plugins/music/status", {}, timeout=15)
        value = (data or {}).get("value") or {}
        keys = ("playing", "paused", "queue", "target", "position")
        ok = status == 200 and (data or {}).get("ok") is not False and all(key in value for key in keys)
        detail = "playing=%s queue=%s target=%s position=%s" % (
            value.get("playing"), value.get("queue"), value.get("target"), value.get("position"))
        return ProbeResult("plugin-music", "音乐状态与队列", ok, detail,
                           {"status": status, "value": json.dumps(value, ensure_ascii=False)[:220]},
                           category="媒体")
