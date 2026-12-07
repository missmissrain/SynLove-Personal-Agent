"""功能：统一注册时间线与知识图谱工具。实现：经记忆服务执行，原有结构化回执保留。
注册参数：root 为项目根，默认从插件位置定位。存储路径由记忆服务配置注入。
"""

import os
from pathlib import Path

from pluginService.plugins.memory.GraphRepository import GraphRepository
from pluginService.plugins.memory.TimelineRepository import TimelineRepository


class Plugin:
    """记忆插件的应用入口，只有隔离 Worker 打开记忆文件。"""

    def __init__(self, root=None):
        """root 为项目根；配置缺省时使用项目运行目录。"""
        self.root = Path(root or Path(__file__).resolve().parents[3])

    def capabilities(self):
        """无参数；返回记忆插件能力。"""
        return ["memory"]

    def handle(self, action, payload):
        """action 为清单登记的工具，payload 为已校验参数。"""
        if os.environ.get("SYNLOVE_SERVICE_WORKER") != "1":
            from microServices.ServiceManager import ServiceManager
            from pluginService.plugins.memory.MemoryClient import MemoryClient
            manager = ServiceManager(self.root)
            manager.ensure_service("memory")
            return MemoryClient(manager.registry.get_service("memory")).call_mcp(action, payload)
        timeline = TimelineRepository(os.environ.get("SYNLOVE_MEMORY_TIMELINE_DIR") or self.root / "runtime/timeline")
        graph = GraphRepository(os.environ.get("SYNLOVE_MEMORY_GRAPH_DIR") or self.root / "runtime/graph")
        result = self._apply(action, payload, timeline, graph)
        return {"content": [], "structuredContent": result}

    @staticmethod
    def _apply(action, args, timeline, graph):
        """action 和 args 描述操作；timeline 与 graph 持有各自的数据文件。"""
        if action == 'admin':
            from pluginService.plugins.memory.MemoryAdministration import MemoryAdministration
            return MemoryAdministration(timeline, graph).handle(args)
        if action == "memory_append":
            return {"written": timeline.append_entry(args.get("entry"))}
        if action == "memory_days":
            return {"days": timeline.days(args.get("limit", 14), args.get("offset", 0))}
        if action == "memory_read":
            return timeline.read_day(args.get("date"), args.get("includeEntries", True))
        if action == "memory_read_window":
            return timeline.read_window(args["since"], args.get("until"), args.get("offset", 0), args.get("limit", 100))
        if action == "memory_search":
            return {'hits': timeline.search(args.get('keyword'), args.get('limit', 20), args.get('from'),
                                           args.get('to'), args.get('userId'), args.get('sessionId'))}
        if action == "memory_update_entry":
            return {"updated": timeline.update_entry(args.get("date"), args.get("entryId"), args.get("patch"))}
        if action == "memory_update_summary":
            return {"updated": timeline.update_summary(args.get("date"), args.get("summary"), args.get("meta"))}
        if action == "memory_update_attachment":
            return {"updated": timeline.update_attachment(args.get("date"), args.get("entryId"),
                                                          args.get("attachmentId"), args.get("description"))}
        if action == "graph_snapshot":
            return graph.snapshot(args.get("includeSummary", False))
        if action == "graph_ensure_center":
            return {"updated": graph.ensure_center()}
        if action == "graph_upsert_person":
            return {"person": graph.upsert_person(args.get("person"))}
        if action == "graph_upsert_edge":
            return {"edge": graph.upsert_edge(args.get("edge"))}
        if action == "graph_watermark":
            return graph.graph_watermark(args.get("update"))
        raise ValueError("未知记忆动作：" + str(action))
