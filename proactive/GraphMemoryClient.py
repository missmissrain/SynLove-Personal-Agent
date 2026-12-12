"""功能：为主动行动服务提供知识图谱与时间线的受控远程接口。
实现：只经 memory 插件 MCP 和管理 HTTP 访问节点、水位、回溯请求及日期记录。
注册参数：root 为项目根；memory 为可注入的公共 MemoryClient。
"""
import uuid

from pluginService.client.MemoryClient import MemoryClient


class GraphMemoryClient:
    """图谱更新器使用的跨服务客户端，不持有记忆库。"""

    def __init__(self, root, memory=None):
        """root 为服务目录所属项目根，memory 为可注入客户端。"""
        self.memory = memory or MemoryClient(root)

    def backfill_status(self):
        """无参数；读取插件持久化的待处理图谱回溯请求。"""
        value = self.memory.admin(uuid.uuid4().hex, "graph-backfill-status")
        return value.get("request")

    def acknowledge_backfill(self, request_id):
        """request_id 为待处理请求标识；只确认这一个请求，保留后来提交的请求。"""
        value = self.memory.admin(uuid.uuid4().hex, "graph-backfill-ack", params={"id": request_id})
        return value.get("acknowledged") is True

    def list_days(self):
        """无参数；分页读取全部日期索引并恢复升序。"""
        days, offset, seen = [], 0, set()
        while True:
            page = self.memory.call("memory_days", {"limit": 100, "offset": offset}).get("days")
            if not isinstance(page, list):
                raise RuntimeError("记忆日期分页协议无效")
            if any(row["date"] in seen for row in page):
                raise RuntimeError("记忆日期分页未前进")
            days.extend(page)
            seen.update(row["date"] for row in page)
            if len(page) < 100:
                return sorted(days, key=lambda row: row["date"])
            offset += len(page)

    def read_day(self, date):
        """date 为时区日期键；读取该日完整权威记录。"""
        return self.memory.call("memory_read", {"date": date, "includeEntries": True})

    def watermark(self):
        """无参数；读取时间戳和同毫秒已处理 ID 的复合水位。"""
        value = self.memory.call("graph_watermark", {})
        return int(value.get("ts") or 0), set(value.get("ids") or [])

    def set_watermark(self, stamp, ids):
        """stamp 为最后记录毫秒，ids 为同毫秒记录 ID；提交复合水位。"""
        return self.memory.call("graph_watermark", {"update": {"ts": stamp, "ids": list(ids)}})

    def snapshot(self):
        """无参数；读取最新图谱节点和关系边。"""
        return self.memory.call("graph_snapshot", {})

    def nodes(self):
        """无参数；返回图谱快照的节点序列。"""
        return self.snapshot().get("nodes", [])

    def find(self, name):
        """name 为正名、稳定 ID 或别名；从插件快照中查找现有节点。"""
        needle = "".join(str(name).lower().split())
        for node in self.nodes():
            if node.get("id") == name or "".join(node.get("name", "").lower().split()) == needle:
                return node
            if any("".join(str(alias).lower().split()) == needle for alias in node.get("aliases") or []):
                return node
        return None

    def ensure_center(self):
        """无参数；请记忆插件幂等建立主人与欣爱两个中心节点。"""
        return self.memory.call("graph_ensure_center", {})

    def upsert_person(self, person):
        """person 为带来源证据的节点补丁；由记忆插件校验并落盘。"""
        return self.memory.call("graph_upsert_person", {"person": person}).get("person")

    def upsert_edge(self, edge):
        """edge 为带来源证据的关系边；由记忆插件校验并落盘。"""
        return self.memory.call("graph_upsert_edge", {"edge": edge}).get("edge")
