"""技能证据门槛：检查候选是否引用本轮真实工具回执；不把格式正确当成事实正确。

参数 transcript 为复盘素材；require_evidence 默认 True。缺少依据或模型降级时仅暂存，
不自动挂载；本门槛不能替代人工语义审查，也不会执行技能中的命令。
"""
import re


class SkillQualityGate:
    """为自动入库提供可核验的最低证据要求。"""

    def __init__(self, transcript, require_evidence=True):
        """transcript 含 evidence 工具回执列表；require_evidence 控制是否要求原文引用。"""
        # 证据来源有两类：会话工具回执（status=returned 前缀）和后台任务回执正文；
        # 两类都必须是本轮素材原文，引用仍要逐字命中，避免把格式正确当成事实正确。
        # 失败回执（status=error / ok:false / 非零退出码）一律不能作为"操作已跑通"的依据。
        self.evidence = [row for row in (transcript or {}).get("evidence", [])
                         if isinstance(row, str) and row.strip() and not self._failed(row)]
        self.required = bool(require_evidence)

    def _failed(self, row):
        """row 为一条证据原文；返回它是否代表失败或未确认的回执。"""
        if re.match(r"^\s*status\s*=\s*(?!returned)\w+", row, re.I):
            return True
        if re.search(r'"(?:ok|success)"\s*:\s*false', row):
            return True
        if re.search(r'"exitCode"\s*:\s*-?[1-9]', row):
            return True
        return False

    def review_content(self, content, fallback=False):
        """content 为完整技能正文；fallback 表示使用降级模型；返回需要暂存审查的原因。"""
        issues = []
        if fallback:
            issues.append("降级模型生成，需核对接口和事实")
        if self.required:
            match = re.search(r"(?m)^## 依据\s*\n([\s\S]*?)(?=^## |\Z)", content)
            quotes = re.findall(r"(?m)^>\s*(.{16,})$", match.group(1)) if match else []
            if not any(quote.strip() in row for quote in quotes for row in self.evidence):
                issues.append("未引用本轮真实工具回执，不能自动确认操作已跑通")
        return issues
