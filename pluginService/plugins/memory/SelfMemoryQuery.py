"""功能：从所属时间线生成欣爱的最近对话和历史检索文本。
实现：分页读取插件仓储，过滤系统注入与预演条目；只在插件服务内访问时间线。
注册参数：timeline 为记忆插件唯一时间线仓储；默认回看三十天。
"""

import time


class SelfMemoryQuery:
    """把权威时间线投影为主人格可读的自我记忆工具结果。"""

    HIDDEN = ("Time sampled while preparing turn", "Browser time zone for this request", "[Context]")

    def __init__(self, timeline):
        """timeline 为所属服务的时间线仓储；本类不持有第二份数据。"""
        self.timeline = timeline

    def _rows(self, days):
        """days 为回看天数；分页取出有效用户和助手消息并按时间排序。"""
        cutoff = (time.time() - max(0.0, float(days)) * 86400) * 1000
        rows, offset = [], 0
        while True:
            page = self.timeline.read_window(cutoff, offset=offset, limit=100)
            for item in page["entries"]:
                message = str(item.get("text") or "").strip()
                role = str(item.get("role") or "").strip()
                if not message or message.startswith(self.HIDDEN) or role not in ("user", "assistant"):
                    continue
                stamp = int(item.get("ts") or 0)
                channel = item.get("channel") or item.get("source") or item.get("channel_id")
                rows.append({"time": stamp, "channel": str(channel).strip() if channel else "other",
                             "role": role, "text": message})
            next_offset = page["nextOffset"]
            if next_offset is None:
                break
            if not isinstance(next_offset, int) or next_offset <= offset:
                raise RuntimeError("记忆分页游标未前进")
            offset = next_offset
        return sorted(rows, key=lambda item: item["time"])

    @staticmethod
    def _label(item):
        """item 为一条对话；生成时间、通道和说话人标签。"""
        stamp = time.strftime("%m-%d %H:%M", time.localtime(item["time"] / 1000))
        who = "对方" if item["role"] == "user" else "我"
        return f"[{stamp}][{item['channel']}] {who}: "

    def recent(self, args):
        """args 含 limit/days/channel；返回近期对话的有界可读文本。"""
        limit = max(1, min(int(args.get("limit", 20)), 100))
        days = float(args.get("days", 30))
        channel = str(args.get("channel", "")).strip().lower()
        rows = self._rows(days)
        if channel:
            rows = [item for item in rows if item["channel"].lower() == channel]
        if not rows:
            return f"最近 {days:g} 天没有找到对话记录。"
        tail = rows[-limit:]
        return "\n".join([f"最近 {len(tail)} 条（共 {len(rows)} 条，回看 {days:g} 天）："] +
                         [self._label(item) + item["text"][:200] for item in tail])

    def search(self, args):
        """args 含 query/days/limit；要求所有关键词出现并返回原话上下文。"""
        query = str(args.get("query", "")).strip()
        if not query:
            raise ValueError("query 不能为空")
        terms = [term.lower() for term in query.split() if term.strip()]
        days = float(args.get("days", 30))
        limit = max(1, min(int(args.get("limit", 10)), 50))
        hits = []
        for item in self._rows(days):
            lowered = item["text"].lower()
            if all(term in lowered for term in terms):
                start = max(0, lowered.find(terms[0]) - 60)
                hits.append((item, item["text"][start:start + 220].replace("\n", " ")))
        if not hits:
            return f"最近 {days:g} 天里没有找到包含「{query}」的记录。"
        tail = hits[-limit:]
        return "\n".join([f"找到 {len(tail)} 条包含「{query}」的记录（最近 {days:g} 天）："] +
                         [self._label(item) + snippet for item, snippet in tail])
