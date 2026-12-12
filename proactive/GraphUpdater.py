"""功能：从时间线记录计算知识图谱节点、关系和用户画像。
实现：小块抽取、候选指代、跨块压缩、逐节点审核、事实落库与新增人物审核。
注册参数：root 为项目根；memory 为记忆远程客户端；model 为 Models 网关；分块默认 2500 字符。
"""
import logging
import os
import re
from pathlib import Path

from kernel.registry.ServiceCatalog import ServiceCatalog
from proactive.GraphMemoryClient import GraphMemoryClient
from proactive.GraphProtocol import GraphProtocol
from services.ModelHubGateway import ModelHubGateway


class GraphUpdater:
    """主动服务拥有的图谱计算器；持久写入只经 memory 插件。"""

    ASSISTANT = "欣爱"
    USER = "主人"

    def __init__(self, root, memory=None, model=None, chunk_chars=None, max_prompt_chars=None):
        """root 为项目根；memory/model 为可注入服务客户端；两个 chars 参数限制上下文。"""
        self.root = Path(root)
        self.memory = memory or GraphMemoryClient(root)
        catalog = ServiceCatalog(root=self.root) if model is None else None
        self.model = model or ModelHubGateway(catalog.get_service("modelhub"))
        self.protocol = GraphProtocol()
        self.chunk_chars = max(100, int(chunk_chars or os.environ.get("DSH_GRAPH_CHUNK_CHARS", 2500)))
        self.max_prompt_chars = max(1000, int(max_prompt_chars or os.environ.get("DSH_GRAPH_MAX_PROMPT_CHARS", 30000)))
        names = {"extract": "GraphExtract.md", "merge": "GraphMerge.md",
                 "review": "GraphReview.md", "new": "GraphNewPerson.md", "profile": "GraphProfile.md"}
        self.rules = {key: (self.root / "prompts" / file).read_text(encoding="utf-8").strip()
                      for key, file in names.items()}

    def _complete(self, rule, body):
        """rule 为提示词种类，body 为材料；经 Models 候选路由获取完整短协议正文。"""
        result = self.model.infer_candidates(self.rules[rule], body, max_tokens=16384)
        value = result.get("value")
        if not isinstance(value, str) or not value.strip():
            raise RuntimeError("图谱模型没有返回完整正文")
        return value.strip()

    def _format_line(self, row):
        """row 为一条对话记录；以图谱规范称呼渲染，避免模型新建说话人节点。"""
        name = self.USER if row["role"] == "user" else self.ASSISTANT
        return f'[{name}] {row["text"]}'

    def _chunks(self, records):
        """records 为时间顺序记录；按字符预算分块，保持单条记录完整。"""
        chunks, current, size = [], [], 0
        for row in records:
            cost = len(row["text"]) + 8
            if current and size + cost > self.chunk_chars:
                chunks.append(current)
                current, size = [], 0
            current.append(row)
            size += cost
        if current:
            chunks.append(current)
        return chunks

    def _canonical(self, fact):
        """fact 为已解析的事实；把说话人别名归一为主人或欣爱。"""
        result = dict(fact)
        for key in ("name", "from", "to"):
            name = result.get(key)
            if name in ("我", "用户", "主人", "本人", "自己"):
                result[key] = self.USER
            elif name in ("欣爱", "助手", "小爱", "你"):
                result[key] = self.ASSISTANT
        return result

    def _render_fact(self, fact):
        """fact 为已解析的事实；转为一行短协议，供证据与后续模型请求复用。"""
        kind = fact["kind"]
        if kind == "person":
            aliases = fact.get("aliases")
            return f'人物|{fact["name"]}' + ("|" + ",".join(aliases) if aliases else "")
        if kind == "attribute":
            return f'属性|{fact["name"]}|{fact["field"]}|{fact["value"]}'
        if kind == "relation":
            return f'关系|{fact["from"]}|{fact["to"]}|{fact["label"]}'
        if kind == "event":
            return f'事件|{fact["name"]}|{fact["date"]}|{fact["description"]}'
        if kind == "unresolved":
            return f'未绑定|{fact["reference"]}|{fact["quote"]}'
        return f'上文|{fact["text"]}'

    def _candidates(self):
        """无参数；从已有节点读取正名与别名，为短协议提供有界候选表。"""
        people = []
        for node in self.memory.nodes():
            people.append(node["name"])
            people.extend(node.get("aliases") or [])
        return people

    def _carry(self, gists, facts, unresolved):
        """gists/facts/unresolved 为滚动上下文；生成下一块使用的有界提要。"""
        parts = []
        if gists:
            parts.extend(("", "【前文提要（前面几块的压缩要点，帮助判断指代）】"))
            parts.extend("- " + item for item in gists[-8:])
        if facts:
            parts.extend(("", "【前面已提取的事实（不要重复输出这些）】"))
            parts.extend(facts[-40:])
        if unresolved:
            parts.extend(("", "【前面未解开的指代】", self.protocol.pending(unresolved)))
        return parts

    def _extract_body(self, records, chunk, start, gists, facts, unresolved):
        """records 为整批，chunk 为当前块，start 为起始序号，其余为滚动上下文。"""
        tail = "\n".join(self._format_line(row) for row in records[max(0, start - 4):start])
        parts = [self.rules["profile"], "", "【已知人物名单（指代词只能从中选择，或用 未绑定）】",
                 self.protocol.candidates(self._candidates())]
        parts.extend(self._carry(gists, facts, unresolved))
        if tail:
            parts.extend(("", "【本块之前的几句（帮助判断指代）】", tail))
        parts.extend(("", "【本块聊天记录】"))
        parts.extend(self._format_line(row) for row in chunk)
        return "\n".join(parts)

    def _merge_body(self, chunk, gists, facts):
        """chunk 为当前块，gists/facts 为旧压缩上下文；构造跨块合并请求。"""
        return "\n".join((self.rules["profile"], "", "【旧的上下文提要】",
                          "\n".join("- " + item for item in gists) if gists else "（无）",
                          "", "【旧的事实清单】", "\n".join(facts) if facts else "（无）",
                          "", "【新的一段聊天记录】",
                          "\n".join(self._format_line(row) for row in chunk)))

    def _collect(self, parsed, date, facts, gists):
        """parsed 为模型解析结果，date 为来源日期；追加事实与提要并返回未绑定指代。"""
        unresolved = []
        for fact in parsed["facts"]:
            if fact["kind"] == "unresolved":
                unresolved.append({"reference": fact["reference"], "quote": fact["quote"]})
            elif fact["kind"] == "gist":
                gists.append(fact["text"])
            else:
                canonical = self._canonical(fact)
                facts.append({"fact": canonical, "date": date,
                              "quote": self._render_fact(canonical)[:80]})
        return unresolved

    def _extract(self, records):
        """records 为新增对话；分块抽取事实，压缩旧上下文并累计坏行与未解指代。"""
        chunks = self._chunks(records)
        facts, gists, carried, unresolved = [], [], [], []
        bad, merged, trimmed, pending = 0, 0, 0, 0
        offset = 0
        for chunk in chunks:
            date = chunk[-1].get("date", "")
            body = self._extract_body(records, chunk, offset, gists, carried, unresolved)
            offset += len(chunk)
            if len(self.rules["extract"]) + len(body) > self.max_prompt_chars and (gists or carried):
                merge_body = self._merge_body(chunk, gists, carried)
                if len(self.rules["merge"]) + len(merge_body) <= self.max_prompt_chars:
                    parsed = self.protocol.parse(self._complete("merge", merge_body))
                    bad += len(parsed["bad_lines"])
                    gists.clear()
                    carried.clear()
                    previous = len(facts)
                    unresolved = self._collect(parsed, date, facts, gists)
                    carried.extend(self._render_fact(item["fact"]) for item in facts[previous:])
                    pending += len(unresolved)
                    merged += 1
                    continue
            while len(self.rules["extract"]) + len(body) > self.max_prompt_chars and (gists or carried):
                if gists:
                    gists.pop(0)
                else:
                    carried.pop(0)
                trimmed += 1
                body = self._extract_body(records, chunk, offset - len(chunk), gists, carried, unresolved)
            if len(self.rules["extract"]) + len(body) > self.max_prompt_chars:
                raise ValueError("图谱单块记录超过模型上下文上限")
            parsed = self.protocol.parse(self._complete("extract", body))
            bad += len(parsed["bad_lines"])
            previous = len(facts)
            unresolved = self._collect(parsed, date, facts, gists)
            pending += len(unresolved)
            carried.extend(self._render_fact(item["fact"]) for item in facts[previous:])
        return {"facts": facts, "chunks": len(chunks), "bad_lines": bad,
                "unresolved": pending, "merged_blocks": merged, "trimmed_prompts": trimmed}

    def _describe(self, node):
        """node 为当前人物节点；生成审核模型可读的档案摘要。"""
        fields = {"aliases": "别名", "birthday": "出生日期", "age": "年龄", "gender": "性别",
                  "status": "状态", "contacts": "联系方式", "location": "所在地",
                  "occupation": "职业", "family_summary": "家庭情况", "notes": "备注"}
        bits = []
        for key, label in fields.items():
            value = node.get(key)
            if value not in (None, "", []):
                bits.append(f'{label}={",".join(value) if isinstance(value, list) else value}')
        return "；".join(bits) if bits else "（空）"

    def _patch(self, updates):
        """updates 为审核或事实字段列表；将认可的中文属性转为节点补丁。"""
        patch = {}
        for row in updates:
            field, value = row["field"], row["value"].strip()
            if not self.protocol.known_field(field):
                continue
            key = self.protocol.map_field(field)
            if key == "age":
                digits = re.sub(r"\D", "", value)
                if digits and 0 < int(digits) < 150:
                    patch[key] = int(digits)
            elif key in ("contacts", "aliases"):
                patch[key] = [item.strip() for item in re.split(r"[,，、;；]", value) if item.strip()]
            elif key == "status":
                patch[key] = ("deceased" if re.search("已故|去世|过世", value) else
                              "lost_contact" if re.search("失联|联系不上", value) else
                              "alive" if re.search("在世|健在", value) else "unknown")
            elif key == "gender":
                patch[key] = "male" if "男" in value else "female" if "女" in value else "unknown"
            elif key == "important_dates":
                match = re.match(r"^(.+?)\s*[:：]?\s*(\d{4}-\d{2}-\d{2}|\d{2}-\d{2})$", value)
                if match:
                    patch[key] = [{"label": match.group(1).strip(), "date": match.group(2)}]
            elif value:
                patch[key] = value
        return patch

    def _notes(self, existing, incoming):
        """existing/incoming 为画像备注；按标签替换旧值并保留其他标签。"""
        merged = {}
        for item in re.split(r"[;；\n]", str(existing) + "；" + str(incoming)):
            item = item.strip()
            if item:
                merged[re.split(r"[：:]", item)[0].strip()] = item
        return "；".join(merged.values())

    def _write(self, extracted, records, full_scan):
        """extracted 为短协议事实，records 为本轮记录；审核节点并提交属性、关系和新人。"""
        facts = extracted["facts"]
        created, updated, touched, reviewed = [], [], set(), {}
        for item in facts:
            fact = item["fact"]
            if fact["kind"] == "person":
                existed = self.memory.find(fact["name"]) is not None
                self.memory.upsert_person({"name": fact["name"],
                    **({"aliases": fact["aliases"]} if "aliases" in fact else {}),
                    "evidence": {"date": item["date"], "note": item["quote"]}})
                if not existed:
                    created.append(fact["name"])
                touched.add(fact["name"])
            elif fact["kind"] == "attribute":
                touched.add(fact["name"])
            elif fact["kind"] == "relation":
                touched.update((fact["from"], fact["to"]))
        names = [node["name"] for node in self.memory.nodes()] if full_scan else sorted(touched)
        bad = extracted["bad_lines"]
        for name in names:
            node = self.memory.find(name)
            if node is None:
                continue
            related = [item for item in facts if item["fact"]["kind"] in ("attribute", "person")
                       and item["fact"].get("name") == name]
            if not related and not (full_scan and name == self.USER):
                continue
            body = "\n".join((self.rules["profile"], "", f'【人物】{node["name"]}',
                              f'【现有档案】{self._describe(node)}', "", "【本次事实】",
                              "\n".join(self._render_fact(item["fact"]) for item in related) if related else "（无）"))
            if full_scan and name == self.USER:
                body += "\n【本轮对话片段（用于推断画像，不是逐字事实来源）】\n"
                body += "\n".join(self._format_line(row) for row in records[-80:])[-6000:]
            result = self.protocol.review(self._complete("review", body))
            bad += len(result["bad_lines"])
            patch = self._patch(result["updates"])
            if not patch:
                continue
            self.memory.upsert_person({"id": node["id"], "name": node["name"], **patch,
                "evidence": {"date": facts[0]["date"] if facts else "", "note": "逐节点审核"}})
            updated.append(node["name"])
            reviewed[node["id"]] = set(patch)
        for item in facts:
            fact = item["fact"]
            if fact["kind"] != "attribute":
                continue
            patch = self._patch([fact])
            existing = self.memory.find(fact["name"])
            if existing:
                for key in reviewed.get(existing["id"], ()):
                    patch.pop(key, None)
            if not patch:
                continue
            if isinstance(patch.get("notes"), str) and existing and existing.get("notes"):
                patch["notes"] = self._notes(existing["notes"], patch["notes"])
            self.memory.upsert_person({"name": fact["name"], **patch,
                **({"id": existing["id"]} if existing and isinstance(patch.get("name"), str) else {}),
                "evidence": {"date": item["date"], "note": item["quote"]}})
        relations = 0
        for item in facts:
            fact = item["fact"]
            if fact["kind"] != "relation":
                continue
            edge = {"from": fact["from"], "to": fact["to"], "label": fact["label"],
                    "evidence": {"date": item["date"], "note": item["quote"]}}
            if fact["from"] != fact["to"] and {fact["from"], fact["to"]} == {self.USER, self.ASSISTANT}:
                edge["kind"] = "address"
            if self.memory.upsert_edge(edge) is not None:
                relations += 1
        lines = [self._render_fact(item["fact"]) for item in facts]
        body = "\n".join(("【已知人物名单】", self.protocol.candidates(self._candidates(), 60),
                          "", "【本次整理出的事实】", "\n".join(lines) if lines else "（无）"))
        while len(self.rules["new"]) + len(body) > self.max_prompt_chars and lines:
            lines.pop(0)
            extracted["trimmed_prompts"] += 1
            body = "\n".join(("【已知人物名单】", self.protocol.candidates(self._candidates(), 60),
                              "", "【本次整理出的事实】", "\n".join(lines)))
        result = self.protocol.parse(self._complete("new", body))
        bad += len(result["bad_lines"])
        for fact in result["facts"]:
            if fact["kind"] == "person" and self.memory.find(fact["name"]) is None:
                self.memory.upsert_person({"name": fact["name"],
                    **({"aliases": fact["aliases"]} if "aliases" in fact else {}),
                    "evidence": {"date": facts[0]["date"] if facts else "", "note": "新增人物审核"}})
                created.append(fact["name"])
            elif fact["kind"] == "relation":
                if self.memory.upsert_edge({"from": fact["from"], "to": fact["to"],
                    "label": fact["label"], "evidence": {
                        "date": facts[0]["date"] if facts else "", "note": "新增人物审核"}}) is not None:
                    relations += 1
        return {"chunks": extracted["chunks"], "facts": len(facts), "bad_lines": bad,
                "people_created": created, "people_updated": updated, "relations_created": relations,
                "unresolved": extracted["unresolved"], "merged_blocks": extracted["merged_blocks"],
                "trimmed_prompts": extracted["trimmed_prompts"]}

    def update(self, records, full_scan=False):
        """records 为时间顺序的新增对话，full_scan 为强制节点审核；返回图谱更新统计。"""
        self.memory.ensure_center()
        extracted = self._extract(records)
        result = self._write(extracted, records, bool(full_scan))
        logging.getLogger("synlove.proactive.graph").info(
            "图谱更新完成：chunks=%s facts=%s bad=%s", result["chunks"], result["facts"], result["bad_lines"])
        return result
