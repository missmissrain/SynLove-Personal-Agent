"""功能：管理记忆服务的所属文件。注册参数：directory 为配置的存储目录。"""

import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from pluginService.plugins.memory.JsonLines import JsonLines


class GraphRepository:
    """维护所属记忆数据及原有磁盘格式。"""

    def __init__(self, directory):
        """directory 为记忆服务配置的存储目录。"""
        self.directory = Path(directory).resolve()
        self.lock = threading.RLock()

    def snapshot(self, include_summary=False):
        """include_summary 为是否附带原图谱摘要；默认只读节点和关系边，保持旧协议。"""
        with self.lock:
            result = {"nodes": JsonLines.read(self.directory / "nodes.jsonl"),
                      "edges": JsonLines.read(self.directory / "edges.jsonl")}
            if include_summary:
                path = self.directory / "graph.md"
                result["summary"] = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
            return result

    def ensure_center(self):
        """无参数；保留旧中心ID与称呼，迁移旧我节点并补建缺失中心，操作幂等。"""
        with self.lock:
            nodes = JsonLines.read(self.directory / "nodes.jsonl")
            edges = JsonLines.read(self.directory / "edges.jsonl")
            has_user = self._find(nodes, '主人') is not None
            for node in nodes:
                if not has_user and self._normal(node.get('name')) == '我':
                    node['name'] = '主人'
                    node['aliases'] = self._merge_list(node.get('aliases', []), ['我'])
                if node.get('status') == 'unknown':
                    node.pop('status')
            by_name = {name: row for name in ('欣爱', '主人') if (row := self._find(nodes, name)) is not None}
            now = int(time.time() * 1000)
            for name in ("欣爱", "主人"):
                if name not in by_name:
                    row = {'id': self._next_id(nodes), 'name': name, 'updated_at': now}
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
            found = (next((row for row in nodes if row.get('id') == person['id']), None)
                     if person.get('id') else self._find(nodes, person['name']))
            now = int(time.time() * 1000)
            if found is None:
                found = {'id': self._next_id(nodes), 'name': person['name'].strip()}
                nodes.append(found)
            elif person.get('id') and person['name'].strip() and self._normal(person['name']) != self._normal(found['name']):
                found['aliases'] = self._merge_list(found.get('aliases', []), [found['name']])
                found['name'] = person['name'].strip()
            for key, value in person.items():
                if key in ('aliases', 'contacts') and isinstance(value, list):
                    found[key] = self._merge_list(found.get(key, []), value)
                elif key == 'important_dates' and isinstance(value, list):
                    dates = {item['label']: item['date'] for item in found.get(key, []) + value}
                    found[key] = [{'label': label, 'date': date} for label, date in dates.items()]
                elif key not in ('id', 'name', 'evidence') and value is not None:
                    found[key] = value
            self._evidence(found, person.get('evidence'))
            found["updated_at"] = now
            JsonLines.write(self.directory / "nodes.jsonl", nodes)
            return found

    def mark_inference_researched(self, key, date):
        """key 为推断主题，date 为调研日期；校验日历日期后更新主人节点备注。"""
        if not isinstance(key, str) or not 1 <= len(key) <= 200:
            raise ValueError("推断主题无效")
        if not isinstance(date, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            raise ValueError("调研日期无效")
        try:
            datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            raise ValueError("调研日期无效") from None
        pattern = re.compile(
            r"(推断-" + re.escape(key) +
            r"[：:]\s*[^（(]+[（(]\s*(?:高|中|低)\s*[，,]\s*\d{4}-\d{2}\s*[，,]\s*)"
            r"(未调研|已调研(?:\s*\d{4}-\d{2}-\d{2})?)(\s*[）)])")
        with self.lock:
            nodes = JsonLines.read(self.directory / "nodes.jsonl")
            person = self._find(nodes, "主人")
            if person is None:
                return {"updated": False, "reason": "person_missing"}
            notes = str(person.get("notes") or "")
            changed, count = pattern.subn(lambda found: found.group(1) + "已调研 " + date + found.group(3),
                                          notes, count=1)
            if not count or changed == notes:
                return {"updated": False, "reason": "inference_missing"}
            person["notes"] = changed
            self._evidence(person, {"date": date, "note": "推断研究"})
            person["updated_at"] = int(time.time() * 1000)
            JsonLines.write(self.directory / "nodes.jsonl", nodes)
            return {"updated": True}

    def upsert_edge(self, edge):
        """edge 为关系字段；按双方节点和标签幂等写入，缺节点时返回空。"""
        if not isinstance(edge, dict):
            raise ValueError("edge 必须是对象")
        with self.lock:
            nodes = JsonLines.read(self.directory / "nodes.jsonl")
            source, target = self._find(nodes, edge.get('from')), self._find(nodes, edge.get('to'))
            if source is None or target is None or source.get("id") == target.get("id"):
                return None
            current = JsonLines.read(self.directory / "edges.jsonl")
            item = dict(edge)
            item["from"], item["to"] = source["id"], target["id"]
            if not str(item.get("label", "")).strip():
                return None
            item['label'] = str(item['label']).strip()
            match = next((row for row in current if row.get('from') == item['from']
                          and row.get('to') == item['to'] and (
                              row.get('label') == item['label'] or item.get('kind') == row.get('kind') == 'address')), None)
            if match is None:
                item.pop('evidence', None)
                current.append(item)
                match = item
            elif item.get('kind') == 'address' and match['label'] != item['label']:
                match['previous_labels'] = [match['label'], *match.get('previous_labels', [])][:8]
                match['label'] = item['label']
            if item.get('kind') is not None:
                match['kind'] = item['kind']
            match['updated_at'] = int(time.time() * 1000)
            self._evidence(match, edge.get('evidence'))
            JsonLines.write(self.directory / 'edges.jsonl', current)
            return match

    @staticmethod
    def _next_id(nodes):
        """nodes为权威节点列表；从真实p编号恢复分配器，不受损坏索引影响或复用已有ID。"""
        seq = max((int(row['id'][1:]) for row in nodes if re.fullmatch(r'p\d+', str(row.get('id')))), default=0)
        return 'p' + str(seq + 1)

    @staticmethod
    def _normal(value):
        """value为姓名或别名；去除空白并统一大小写，保持旧仓储匹配规则。"""
        return ''.join(str(value or '').split()).casefold()

    @classmethod
    def _find(cls, nodes, name):
        """nodes为所属图谱快照，name为ID/姓名/别名；不创建或改名节点。"""
        if not cls._normal(name):
            return None
        return next((row for row in nodes if row.get('id') == name or any(
            cls._normal(value) == cls._normal(name) for value in [row.get('name'), *(row.get('aliases') or [])])), None)

    @staticmethod
    def _merge_list(old, added):
        """old/added为字符串列表；保留已有顺序并合并非空新值。"""
        return list(dict.fromkeys(item.strip() for item in old + added if isinstance(item, str) and item.strip()))

    @staticmethod
    def _evidence(row, evidence):
        """row为节点或边，evidence为可选来源；按日期/摘录去重，最多保留最近12条。"""
        if isinstance(evidence, dict):
            sources = list(row.get('sources', []))
            if not any(item.get('date') == evidence.get('date') and item.get('note') == evidence.get('note') for item in sources):
                sources.append(evidence)
            row['sources'] = sources[-12:]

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
            elif (self.directory / 'index.json').is_file():
                try:
                    old = json.loads((self.directory / 'index.json').read_text('utf-8'))
                    if 'last_update_ms' in old:
                        current = {'ts': old['last_update_ms'], 'ids': old.get('last_update_ids', [])}
                except (OSError, ValueError):
                    current = {}
            if isinstance(update, dict):
                ts = int(update.get('ts', 0))
                if ts < current.get('ts', 0):
                    return current
                ids = current.get('ids', []) if ts == current.get('ts') else []
                current = {'ts': ts, 'ids': list(dict.fromkeys(ids + list(update.get('ids', []))))[-200:]}
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(current, ensure_ascii=False), encoding="utf-8")
            return current
