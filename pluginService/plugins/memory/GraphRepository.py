"""功能：管理记忆服务的所属文件。注册参数：directory 为配置的存储目录。"""

import json
import threading
import time
from pathlib import Path
from pluginService.plugins.memory.JsonLines import JsonLines


class GraphRepository:
    """维护所属记忆数据及原有磁盘格式。"""

    def __init__(self, directory):
        """directory 为记忆服务配置的存储目录。"""
        self.directory = Path(directory).resolve()
        self.lock = threading.RLock()

    def snapshot(self):
        """无参数；读取图谱节点和关系边，供远程查询使用。"""
        with self.lock:
            return {"nodes": JsonLines.read(self.directory / "nodes.jsonl"),
                    "edges": JsonLines.read(self.directory / "edges.jsonl")}

    def ensure_center(self):
        """无参数；建立图谱中心节点和互相称呼，操作幂等。"""
        with self.lock:
            nodes = JsonLines.read(self.directory / "nodes.jsonl")
            edges = JsonLines.read(self.directory / "edges.jsonl")
            by_name = {str(row.get("name")): row for row in nodes}
            now = int(time.time() * 1000)
            for name in ("欣爱", "主人"):
                if name not in by_name:
                    row = {"id": f"memory-{len(nodes) + 1}", "name": name, "updated_at": now}
                    nodes.append(row)
                    by_name[name] = row
            JsonLines.write(self.directory / "nodes.jsonl", nodes)
            pairs = (("欣爱", "主人", "主人"), ("主人", "欣爱", "欣爱"))
            for source, target, label in pairs:
                left, right = by_name[source]["id"], by_name[target]["id"]
                if not any(edge.get("from") == left and edge.get("to") == right and edge.get("kind") == "address"
                           for edge in edges):
                    edges.append({"from": left, "to": right, "label": label, "kind": "address", "updated_at": now})
            JsonLines.write(self.directory / "edges.jsonl", edges)
        return True

    def upsert_person(self, person):
        """person 为人物字段；按 id 或姓名匹配并合并显式字段。"""
        if not isinstance(person, dict) or not str(person.get("name", "")).strip():
            raise ValueError("person.name 不能为空")
        with self.lock:
            nodes = JsonLines.read(self.directory / "nodes.jsonl")
            found = next((row for row in nodes if person.get("id") and row.get("id") == person["id"]
                          or not person.get("id") and row.get("name") == person["name"]), None)
            now = int(time.time() * 1000)
            if found is None:
                found = {"id": f"memory-{int(time.time() * 1000000)}", "name": str(person["name"]).strip()}
                nodes.append(found)
            for key, value in person.items():
                if key not in ("id",) and value is not None:
                    found[key] = value
            found["updated_at"] = now
            JsonLines.write(self.directory / "nodes.jsonl", nodes)
            return found

    def upsert_edge(self, edge):
        """edge 为关系字段；按双方节点和标签幂等写入，缺节点时返回空。"""
        if not isinstance(edge, dict):
            raise ValueError("edge 必须是对象")
        with self.lock:
            nodes = JsonLines.read(self.directory / "nodes.jsonl")
            source = next((row for row in nodes if row.get("id") == edge.get("from")
                           or row.get("name") == edge.get("from")), None)
            target = next((row for row in nodes if row.get("id") == edge.get("to")
                           or row.get("name") == edge.get("to")), None)
            if source is None or target is None or source.get("id") == target.get("id"):
                return None
            current = JsonLines.read(self.directory / "edges.jsonl")
            item = dict(edge)
            item["from"], item["to"] = source["id"], target["id"]
            if not str(item.get("label", "")).strip():
                return None
            match = next((row for row in current if row.get("from") == item["from"]
                          and row.get("to") == item["to"] and row.get("label") == item["label"]), None)
            if match is None:
                item["updated_at"] = int(time.time() * 1000)
                current.append(item)
                JsonLines.write(self.directory / "edges.jsonl", current)
                return item
            return match

    def graph_watermark(self, update=None):
        """update 为可选的 ts/ids；返回持久化的复合水位。"""
        path = self.directory / "watermark.json"
        with self.lock:
            current = {}
            if path.exists():
                try:
                    current = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    current = {}
            if isinstance(update, dict):
                current = {"ts": int(update.get("ts", 0)), "ids": list(update.get("ids", []))}
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(current, ensure_ascii=False), encoding="utf-8")
            return current
