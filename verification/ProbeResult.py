"""能力探测结果记录。

功能：统一承载单项能力的判定结果，供探测器和报告共用，避免各探测各自维护状态。
注册参数：无（纯数据对象）。
默认参数：title 为空串、detail 为空串、evidence 为空字典、skipped 为 False。
"""


class ProbeResult:
    """一条能力探测结果。"""

    def __init__(self, case_id, title, ok, detail="", evidence=None, skipped=False, category=""):
        """case_id 为稳定标识；title 为中文能力名；ok 为是否通过；skipped 表示不具备验证条件。"""
        self.case_id = case_id
        self.title = title
        self.ok = bool(ok)
        self.detail = detail or ""
        self.evidence = evidence or {}
        self.skipped = bool(skipped)
        self.category = category

    def to_dict(self):
        """无参数；返回可直接写入 JSON 的字典。"""
        return {"id": self.case_id, "title": self.title, "category": self.category,
                "ok": self.ok, "skipped": self.skipped, "detail": self.detail[:600],
                "evidence": self.evidence}

    def status(self):
        """无参数；返回 PASS/FAIL/SKIP 三态文本。"""
        if self.skipped:
            return "SKIP"
        return "PASS" if self.ok else "FAIL"
