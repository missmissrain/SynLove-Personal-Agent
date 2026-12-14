"""功能：主动研究跨服务访问的统一出口。
实现：图谱和记事簿经记忆 MCP、公开搜索经抓取 MCP、推理经 Models、播报经 Channels。
注册参数：root 为项目根；registry 为可注入 ServiceCatalog；默认各地址由服务目录读取。
"""
import hashlib
import json
from urllib.parse import urlencode

from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.HttpJson import JsonHttpClient
from kernel.transport.McpHttpClient import McpHttpClient
from pluginService.client.MemoryClient import MemoryClient
from services.ModelHubGateway import ModelHubGateway
from kernel.security.ServiceCredential import ServiceCredential


class ProactiveResearchGateway:
    """主动服务唯一的研究跨服务客户端集合；不读取其他服务的库。"""

    def __init__(self, root, registry=None, memory=None, crawler=None, model=None, channel=None):
        """root 为项目根；registry/memory/crawler/model/channel 为隔离测试替身。"""
        catalog = registry or ServiceCatalog(root=root)
        plugin = catalog.get_service("plugins")
        token = ServiceCredential.resolve_key(plugin)
        self.memory = memory or MemoryClient(root)
        self.crawler = crawler or McpHttpClient(plugin["baseURL"].rstrip("/") + "/mcp",
                                                token=token, timeout=plugin["timeoutSeconds"])
        self.model = model or ModelHubGateway(catalog.get_service("modelhub"))
        cfg = catalog.get_service("channels")
        self.channel = channel or JsonHttpClient(cfg["baseURL"].removesuffix("/v1"),
                                                 token=ServiceCredential.resolve_key(cfg),
                                                 timeout=cfg["timeoutSeconds"])

    def graph(self):
        """无参数；从记忆插件读取图谱快照，返回主人节点或 None。"""
        value = self.memory.call("graph_snapshot", {})
        nodes = value.get("nodes")
        if not isinstance(nodes, list):
            raise RuntimeError("图谱快照缺少节点")
        return next((row for row in nodes if isinstance(row, dict)
                     and (row.get("name") == "主人" or "主人" in (row.get("aliases") or []))), None)

    def mark_researched(self, key, day):
        """key/day 为推断主题与调研日期；交记忆插件按最新主人备注原子标记。"""
        value = self.memory.call("graph_mark_inference_researched", {"key": key, "date": day})
        if not isinstance(value, dict) or not isinstance(value.get("updated"), bool):
            raise RuntimeError("图谱标记回执无效")
        return value["updated"]

    def notebook(self, operation, params=None):
        """operation/params 为记事簿固定动作与参数；返回记忆插件的结构化回执。"""
        return self.memory.call("notebook_call", {"operation": operation, "params": params or {}})

    def last_user_at(self):
        """无参数；从记忆插件时间线读取最近用户消息的毫秒时间戳。"""
        days = self.memory.call("memory_days", {"limit": 3}).get("days", [])
        latest = 0
        for day in days:
            rows = self.memory.call("memory_read", {"date": day["date"]}).get("entries", [])
            latest = max(latest, max((int(row.get("ts") or 0) for row in rows
                                      if isinstance(row, dict) and row.get("role") == "user"), default=0))
        return latest or None

    def search(self, query, limit=6):
        """query/limit 为搜索词和结果上限；只将 Bing RSS 地址交给抓取插件。"""
        if not isinstance(query, str) or not query.strip():
            raise ValueError("搜索词为空")
        url = "https://cn.bing.com/search?" + urlencode({
            "q": query.strip(), "format": "rss", "count": min(8, max(1, int(limit)))})
        reply = self.crawler.call_tool("crawler_feed", {"route": url, "limit": limit})
        if reply.get("isError"):
            raise RuntimeError("公开搜索失败")
        value = reply.get("structuredContent")
        if value is None:
            content = reply.get("content")
            if (isinstance(content, list) and len(content) == 1
                    and isinstance(content[0], dict) and content[0].get("type") == "text"):
                try:
                    value = json.loads(content[0].get("text", ""))
                except (TypeError, ValueError):
                    raise RuntimeError("抓取插件返回的搜索结果无效") from None
        if not isinstance(value, dict) or not isinstance(value.get("items"), list):
            raise RuntimeError("抓取插件返回的搜索结果无效")
        return value["items"]

    def complete(self, guidance, text):
        """guidance/text 为提示词与研究材料；使用 Models 候选路由生成文本。"""
        value = self.model.infer_candidates(guidance, text)
        result = value.get("value")
        if not isinstance(result, str) or not result.strip():
            raise RuntimeError("模型生成结果为空")
        return result.strip()

    def notify(self, text, key=None):
        """text 为播报正文，key 为稳定事件标识；由 Channels 持久通知入口确认排队。"""
        if not isinstance(text, str) or not text.strip():
            return False
        key = hashlib.sha256(str(key if key is not None else text).encode("utf-8")).hexdigest()
        try:
            reply = self.channel.request_json("POST", "/v1/notifications", {"text": text, "key": key})
        except (OSError, ValueError):
            return False
        return reply.get("ok") is True and (reply.get("value") or {}).get("state") == "queued"
