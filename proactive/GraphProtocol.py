"""功能：解释主动行动服务的知识图谱中文短协议。
实现：逐行解析人物、属性、关系、事件、未绑定指代和上文提要；保留坏行以供诊断。
注册参数：无需参数；字段映射与候选数为类内固定协议。
"""
import re


class GraphProtocol:
    """图谱模型的容错文本协议与属性字段映射。"""

    FIELDS = {
        "姓名": "name", "别名": "aliases", "出生日期": "birthday", "生日": "birthday",
        "年龄": "age", "性别": "gender", "状态": "status", "联系方式": "contacts",
        "电话": "contacts", "所在地": "location", "职业": "occupation",
        "家庭情况": "family_summary", "重要日期": "important_dates", "备注": "notes",
    }

    def map_field(self, field):
        """field 为模型使用的中文字段名；返回图谱节点字段名。"""
        key = str(field).strip()
        return self.FIELDS.get(key, key)

    def known_field(self, field):
        """field 为中文属性字段；判断协议是否支持此字段。"""
        return str(field).strip() in self.FIELDS

    def parse(self, text):
        """text 为模型短协议正文；返回有效事实与坏行，单行错误不影响其他行。"""
        facts, bad = [], []
        for raw in str(text).split("\n"):
            line = re.sub(r"^[-*]\s*", "", raw.strip())
            if not line or line == "无" or line.startswith("#"):
                continue
            parts = [item.strip() for item in line.split("|")]
            tag = parts[0]
            at = lambda index: parts[index] if index < len(parts) else ""
            if tag == "人物" and at(1):
                aliases = [item.strip() for item in re.split(r"[,，、]", at(2)) if item.strip()]
                facts.append({"kind": "person", "name": at(1), **({"aliases": aliases} if aliases else {})})
            elif tag == "属性" and all(at(index) for index in (1, 2, 3)):
                facts.append({"kind": "attribute", "name": at(1), "field": at(2), "value": at(3)})
            elif tag == "关系" and all(at(index) for index in (1, 2, 3)):
                facts.append({"kind": "relation", "from": at(1), "to": at(2), "label": at(3)})
            elif tag == "事件" and at(1) and at(3):
                facts.append({"kind": "event", "name": at(1), "date": at(2), "description": at(3)})
            elif tag == "未绑定" and at(1):
                facts.append({"kind": "unresolved", "reference": at(1), "quote": at(3) or at(2)})
            elif tag == "上文" and "|".join(parts[1:]).strip():
                facts.append({"kind": "gist", "text": "|".join(parts[1:]).strip()})
            else:
                bad.append(line)
        return {"facts": facts, "bad_lines": bad}

    def candidates(self, people, limit=30):
        """people 为姓名与别名序列，limit 为数量上限；按首次出现去重并保留最近候选。"""
        unique = []
        for item in people:
            value = str(item).strip()
            if value and value not in unique:
                unique.append(value)
        return "、".join(unique[-limit:]) if unique else "（暂无已知人物）"

    def pending(self, items, limit=5):
        """items 为未解析的指代记录，limit 为显示上限；渲染下一块使用的短上下文。"""
        return "\n".join(f'- "{item["reference"]}" → 可能指：{item["quote"]}' for item in items[-limit:])

    def review(self, text):
        """text 为逐节点审核正文；只解析更新字段和值，返回坏行供诊断。"""
        updates, bad = [], []
        for raw in str(text).split("\n"):
            line = re.sub(r"^[-*]\s*", "", raw.strip())
            if not line or line == "无" or line.startswith("#"):
                continue
            parts = [item.strip() for item in line.split("|")]
            if parts[0] != "更新" or len(parts) < 3 or not parts[1]:
                bad.append(line)
            else:
                updates.append({"field": parts[1], "value": "|".join(parts[2:])})
        return {"updates": updates, "bad_lines": bad}
