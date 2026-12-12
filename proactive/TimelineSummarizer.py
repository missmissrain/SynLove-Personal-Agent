"""功能：为主动服务生成单日时间线摘要。
实现：读取独立提示词，按字符预算分块，调用 Models 候选推理并合并结果。
注册参数：root 为项目根；model 为可注入模型网关；chunk_chars 默认 24000，max_tokens 默认 8000。
"""
from pathlib import Path

from kernel.registry.ServiceCatalog import ServiceCatalog
from services.ModelHubGateway import ModelHubGateway


class TimelineSummarizer:
    """只负责摘要文本计算，不访问记忆数据目录。"""

    def __init__(self, root, model=None, chunk_chars=24000, max_tokens=8000):
        """root 为项目根；model 为 Models 网关；chunk_chars 和 max_tokens 为单次预算。"""
        self.root = Path(root)
        catalog = ServiceCatalog(root=self.root) if model is None else None
        self.model = model or ModelHubGateway(catalog.get_service("modelhub"))
        self.rules = (self.root / "prompts" / "TimelineSummary.md").read_text(encoding="utf-8").strip()
        self.chunk_chars = max(1000, int(chunk_chars))
        self.max_tokens = max(1, min(32768, int(max_tokens)))

    def _render(self, entries):
        """entries 为当日记录；渲染用户、助手与媒体描述，供模型阅读。"""
        lines = []
        for item in entries:
            role = "用户" if item.get("role") == "user" else "助手"
            lines.append(f'[{role}] {str(item.get("text") or "").strip()}')
            for attach in item.get("attachments") or []:
                if isinstance(attach, dict):
                    name = " " + str(attach["name"]) if attach.get("name") else ""
                    lines.append(f'  [图片{name}] {attach.get("description") or "(无描述)"}')
        return "\n".join(lines)

    def _complete(self, text, tokens):
        """text 为待整理记录；tokens 为输出上限；返回正文和实际模型标识。"""
        result = self.model.infer_candidates(self.rules, text, max_tokens=tokens)
        value = result.get("value")
        if not isinstance(value, str) or not value.strip():
            raise ValueError("时间线摘要正文为空")
        return value.strip(), f'{result.get("provider", "")}/{result.get("model", "")}'.strip("/")

    def summarize(self, date, entries):
        """date 为日期键，entries 为当日全部记录；长记录先分段再合并。"""
        rendered = self._render(entries)
        if len(rendered) <= self.chunk_chars:
            return self._complete(f"【数据】\n日期：{date}\n对话记录：\n{rendered}", self.max_tokens)
        chunks, current, size = [], [], 0
        for item in entries:
            cost = len(str(item.get("text") or "")) + 16
            if current and size + cost > self.chunk_chars:
                chunks.append(current)
                current, size = [], 0
            current.append(item)
            size += cost
        if current:
            chunks.append(current)
        parts, model = [], ""
        for index, chunk in enumerate(chunks, 1):
            part, model = self._complete(
                f"【数据】\n这是当天第 {index}/{len(chunks)} 段记录，请只整理这一段：\n{self._render(chunk)}", 4000)
            parts.append(f"【第 {index} 段】\n{part}")
        merged, model = self._complete(
            "【数据】\n下面是同一天各段的小结，请合并成一份当天摘要（格式同上，不要照抄段落编号）：\n\n"
            + "\n\n".join(parts), self.max_tokens)
        return merged, model
