"""功能：在主动服务内执行画像推断研究、资料搜索、记事簿沉淀和预算调度。
实现：状态只写主动仓储；画像和记事簿经记忆插件，搜索经抓取插件，推理经 Models。
注册参数：root 为项目根；gateway/state 可注入；每日上限默认 3 次，成功间隔默认 48 至 72 小时。
"""
import os
import hashlib
import random
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

from proactive.ProactiveResearchGateway import ProactiveResearchGateway
from proactive.ProactiveStateRepository import ProactiveStateRepository


class ProactiveResearcher:
    """主动研究唯一执行器；按原有研究状态机保留预算与失败重试语义。"""

    PATTERN = re.compile(
        r"推断-([^：:\n；;]+)[：:]\s*([^（(]+)[（(]\s*(高|中|低)\s*[，,]\s*"
        r"(\d{4}-\d{2})\s*[，,]\s*(未调研|已调研(?:\s*\d{4}-\d{2}-\d{2})?)\s*[）)]")

    def __init__(self, root, gateway=None, state=None):
        """root 为提示词所在项目根；gateway/state 为跨服务和持久仓储替身。"""
        self.root = Path(root)
        self.gateway = gateway or ProactiveResearchGateway(root)
        self.state = state or ProactiveStateRepository(root)
        self.maximum = max(1, int(os.environ.get("DSH_PROACTIVE_MAX_PER_DAY", "3")))
        self.min_gap = max(1, float(os.environ.get("DSH_PROACTIVE_GAP_HOURS_MIN", "48"))) * 3600000
        self.max_gap = max(self.min_gap, float(os.environ.get("DSH_PROACTIVE_GAP_HOURS_MAX", "72")) * 3600000)
        self.plan_guidance = (self.root / "prompts" / "InferenceResearch.md").read_text(encoding="utf-8")
        self.summary_guidance = (self.root / "prompts" / "InferenceDigest.md").read_text(encoding="utf-8")

    def run_due(self, now=None, force=False):
        """now 为毫秒时间，force 为显式忽略节奏与预算；执行一轮并返回明确状态。"""
        now = int(now if now is not None else time.time() * 1000)
        state = self.state.state()
        if "next_research_at" not in state and not force:
            self._schedule_check(now, "cold_start")
            return {"status": "cold_start"}
        if not force and now < state["next_research_at"]:
            return {"status": "not_due"}
        person = self.gateway.graph()
        notes = str((person or {}).get("notes") or "")
        candidates = self._inferences(notes)
        entries = self.gateway.notebook("notebook_entries").get("entries", [])
        if not isinstance(entries, list):
            raise RuntimeError("记事簿条目回执无效")
        skipped = set(self.state.skipped_keys([row["key"] for row in candidates], now))
        candidate = self._pick(candidates, entries, self.state.cards(), skipped, now)
        if candidate is None:
            status = "no_candidate" if not any(self._actionable(row) for row in candidates) else "no_need"
            self._schedule_check(now, status)
            return {"status": status}
        if not force and not self.state.has_budget(now, self.maximum):
            self._schedule_check(now, "budget")
            return {"status": "budget"}
        outcome = self._research(candidate, person, notes, now)
        if outcome == "success":
            if not force:
                self.state.consume_budget(now)
            self.state.set_state({"next_research_at": int(
                now + self.min_gap + random.random() * max(1, self.max_gap - self.min_gap))})
        else:
            self._schedule_check(now, "retry" if outcome == "temporary_failure" else "skipped")
        return {"status": outcome, "key": candidate["key"]}

    def _inferences(self, notes):
        """notes 为主人画像备注；解析所有格式正确的推断行。"""
        rows = []
        for found in self.PATTERN.finditer(notes):
            status = found.group(5).strip()
            date = re.search(r"\d{4}-\d{2}-\d{2}", status)
            rows.append({"key": found.group(1).strip(), "text": found.group(2).strip(),
                         "confidence": found.group(3), "evidence_month": found.group(4),
                         "status": status, "researched_at": date.group(0) if date else None,
                         "raw": found.group(0)})
        return rows

    @staticmethod
    def _actionable(row):
        """row 为画像推断；过滤仅适合沉淀、不适合联网研究的私密习惯主题。"""
        if len(row["text"]) < 4:
            return False
        return re.search(r"沟通|性格|习惯|厌恶|偏好|情绪|健康|作息",
                         row["key"] + row["text"]) is None

    def _pick(self, candidates, entries, cards, skipped, now):
        """candidates/entries/cards/skipped/now 为推断、记事簿、卡片、跳过键和时间；优先恢复部分成功的研究。"""
        rows = []
        cards_by_id = {card.get("id") for card in cards if isinstance(card, dict)}
        for item in candidates:
            if not self._actionable(item) or item["confidence"] == "低" or item["key"] in skipped:
                continue
            recent = [entry for entry in entries if isinstance(entry, dict)
                      and entry.get("topic_id") == "inference-" + item["key"]
                      and now - entry.get("created_at", 0) < entry.get("fresh_hours", 0) * 3600000]
            recover = next((entry for entry in recent
                            if str(entry.get("id") or "").startswith("note-inference-")
                            and "proactive-" + entry["id"][15:] not in cards_by_id), None)
            if recover is not None:
                rows.append({**item, "recovery": recover})
                continue
            if recent:
                continue
            researched = item["researched_at"]
            if researched:
                try:
                    if now - datetime.strptime(researched, "%Y-%m-%d").timestamp() * 1000 < 86400000:
                        continue
                except ValueError:
                    pass
            rows.append(item)
        rows.sort(key=lambda item: ("recovery" in item, item["status"] == "未调研",
                                    {"高": 3, "中": 2, "低": 1}[item["confidence"]],
                                    item["evidence_month"]), reverse=True)
        return rows[0] if rows else None

    def _research(self, candidate, person, notes, now):
        """candidate/person/notes/now 为选中推断、节点、备注和时间；完成一次研究并沉淀。"""
        recovered = candidate.get("recovery")
        if recovered is not None:
            self.state.append_card({
                "id": "proactive-" + recovered["id"][15:],
                "topic_id": "inference-" + candidate["key"], "title": "推断：" + candidate["key"],
                "text": recovered["summary"], "sources": recovered.get("sources") or [],
                "created_at": recovered["created_at"], "status": "pending"})
            if person is not None:
                self.gateway.mark_researched(candidate["key"],
                                             datetime.fromtimestamp(now / 1000).astimezone().strftime("%Y-%m-%d"))
            return "success"
        try:
            recent = self.gateway.notebook("notebook_recent", {"days": 14, "now": now, "limit": 8})
            lines = []
            for entry in recent.get("entries", []):
                freshness = "还有效" if now - entry["created_at"] < entry["fresh_hours"] * 3600000 else "已过期"
                lines.append(f"- {freshness}｜{entry['title']}：{entry['summary'][:120]}")
            planning = "\n".join((f"【画像推断】{candidate['text']}（{candidate['confidence']}，"
                                   f"{candidate['evidence_month']}）", "【主人画像】", notes[:1200],
                                   "【最近查过】", "\n".join(lines) or "（无）"))
            raw = self.gateway.complete(self.plan_guidance, planning)
        except Exception:
            return "temporary_failure"
        if raw == "无" or (raw.startswith("无") and len(raw) <= 6):
            self.state.mark_skipped(candidate["key"], now + 7 * 86400000)
            return "skipped"
        lines = [line.strip() for line in raw.splitlines() if line.strip()]
        clean = lambda value: re.sub(r"^(搜索词|搜索|查询|query|问题|想回答的问题)[：:]\s*",
                                     "", value, flags=re.I).strip()
        query = clean(lines[0])[:60] if lines else ""
        question = clean(lines[1])[:120] if len(lines) > 1 else candidate["text"]
        if len(query) < 2:
            return "temporary_failure"
        try:
            found = self.gateway.search(query, 6)
            sources = [row for row in found if isinstance(row, dict)
                       and str(row.get("link") or "").startswith(("https://", "http://"))][:6]
            if not sources:
                return "temporary_failure"
            content = "\n\n".join(str(row.get("title") or "") + "\n" +
                                  str(row.get("snippet") or "") for row in sources)[:6000]
            material = "\n".join((f"【画像推断】{candidate['text']}（{candidate['confidence']}，"
                                  f"{candidate['evidence_month']}）", f"【想回答的问题】{question}",
                                  "【搜索正文】", content, "【来源】",
                                  "\n".join("- " + row["link"] for row in sources)))
            text = self.gateway.complete(self.summary_guidance, material)
        except Exception:
            return "temporary_failure"
        if text == "无" or (text.startswith("无") and len(text) <= 12):
            self.state.mark_skipped(candidate["key"], now + 3 * 86400000)
            return "skipped"
        source_urls = [row["link"] for row in sources[:3]]
        stamp = datetime.fromtimestamp(now / 1000).astimezone().strftime("%Y-%m-%d")
        identity = hashlib.sha256((candidate["key"] + "\n" + stamp).encode("utf-8")).hexdigest()[:20]
        self.gateway.notebook("notebook_append", {
            "id": "note-inference-" + identity,
            "topic_id": "inference-" + candidate["key"], "kind": "inference",
            "title": "推断：" + candidate["key"], "summary": text, "sources": source_urls,
            "fresh_hours": self._fresh_hours(candidate), "created_at": now})
        self.state.append_card({
            "id": "proactive-" + identity,
            "topic_id": "inference-" + candidate["key"], "title": "推断：" + candidate["key"],
            "text": text, "sources": source_urls, "created_at": now, "status": "pending"})
        self.state.mark_skipped(candidate["key"], 0)
        if person is not None:
            self.gateway.mark_researched(candidate["key"],
                                         datetime.fromtimestamp(now / 1000).astimezone().strftime("%Y-%m-%d"))
        return "success"

    @staticmethod
    def _fresh_hours(candidate):
        """candidate 为推断；按主题选择原有的保鲜小时数。"""
        text = candidate["key"] + candidate["text"]
        if re.search(r"旅行|机票|价格|显卡|购买|酒店", text):
            return 72
        if re.search(r"项目|部署|技术|学习", text):
            return 168
        return 96

    def _schedule_check(self, now, reason):
        """now/reason 为当前毫秒和状态原因；安排首次、重试、预算或常规检查。"""
        if reason == "cold_start":
            delay = 5 * 60000
        elif reason == "retry":
            delay = 3600000
        elif reason == "budget":
            day = datetime.fromtimestamp(now / 1000).astimezone()
            next_day = (day + timedelta(days=1)).replace(hour=0, minute=30, second=0, microsecond=0)
            delay = max(60000, int(next_day.timestamp() * 1000 - now))
        else:
            delay = 6 * 3600000
        self.state.set_state({"next_research_at": now + delay})
