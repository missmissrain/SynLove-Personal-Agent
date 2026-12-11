"""功能：统一注册时间线与知识图谱工具。
实现：插件服务自身持有记忆插件的唯一存储实现，Worker 与公共 HTTP 入口使用同一动作分发；不再启动或转发到第二套 memory 服务。
注册参数：root 为项目根，默认从插件位置定位；存储目录优先取显式环境注入，其次取 ServiceCatalog.plugins。
"""

import os
from pathlib import Path

from pluginService.plugins.memory.GraphRepository import GraphRepository
from pluginService.plugins.memory.TimelineRepository import TimelineRepository
from kernel.registry.ServiceCatalog import ServiceCatalog


class Plugin:
    """记忆插件的唯一应用入口，公共服务与 Worker 共用同一实现。"""

    def __init__(self, root=None):
        """root 为项目根；配置缺省时使用项目运行目录。"""
        self.root = Path(root or Path(__file__).resolve().parents[3])
        try:
            catalog = ServiceCatalog(root=self.root)
            cfg = catalog.get_service("plugins")
        except FileNotFoundError:
            cfg = {}
        self.timeline_dir = self._directory(os.environ.get("SYNLOVE_MEMORY_TIMELINE_DIR")
                                            or cfg.get("timelineDir")
                                            or "runtime/timeline")
        self.graph_dir = self._directory(os.environ.get("SYNLOVE_MEMORY_GRAPH_DIR")
                                         or cfg.get("graphDir")
                                         or "runtime/graph")

    def _directory(self, value):
        """value 为显式或目录登记的存储路径；相对路径按项目根解析。"""
        path = Path(value)
        return (path if path.is_absolute() else self.root / path).resolve()

    def capabilities(self):
        """无参数；返回记忆插件能力。"""
        return ["memory"]

    def handle(self, action, payload):
        """action 为清单登记的工具，payload 为已校验参数。"""
        timeline = TimelineRepository(self.timeline_dir)
        graph = GraphRepository(self.graph_dir)
        result = self._apply(action, payload, timeline, graph)
        if action in ("self_memory_recent", "self_memory_search"):
            return {"content": [{"type": "text", "text": result["text"]}], "structuredContent": result}
        return {"content": [], "structuredContent": result}

    @staticmethod
    def _apply(action, args, timeline, graph):
        """action 和 args 描述操作；timeline 与 graph 持有各自的数据文件。"""
        if action == 'admin':
            from pluginService.plugins.memory.MemoryAdministration import MemoryAdministration
            return MemoryAdministration(timeline, graph).handle(args)
        if action in ("self_memory_recent", "self_memory_search"):
            from pluginService.plugins.memory.SelfMemoryQuery import SelfMemoryQuery
            query = SelfMemoryQuery(timeline)
            text = query.recent(args) if action == "self_memory_recent" else query.search(args)
            return {"text": text}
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
