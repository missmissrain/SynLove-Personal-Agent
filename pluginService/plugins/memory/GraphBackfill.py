"""功能：持久保存知识图谱的回溯重算请求。
实现：记忆插件独占请求文件，使用随机请求 ID 防止旧执行确认覆盖新请求。
注册参数：directory 为图谱仓储目录；days 默认 30、上限 90。
"""

import json
import uuid
from pathlib import Path

from kernel.storage.AtomicJson import AtomicJson


class GraphBackfill:
    """图谱回溯请求的唯一持久入口。"""

    def __init__(self, directory):
        """directory 为图谱所属目录；请求文件固定在该目录内。"""
        self.path = Path(directory) / "backfillRequest.json"

    def request(self, days=30, full_scan=False):
        """days 为回溯天数；full_scan 表示完整重扫；写入新请求并返回稳定 ID。"""
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 90:
            raise ValueError("回溯天数必须是 1 至 90 的整数")
        if not isinstance(full_scan, bool):
            raise ValueError("完整重扫标记必须是布尔值")
        if self.path.parent.is_symlink() or self.path.is_symlink():
            raise ValueError("回溯请求文件不能是符号链接")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        row = {"id": uuid.uuid4().hex, "days": days, "fullScan": full_scan}
        AtomicJson.write(self.path, row)
        return row

    def pending(self):
        """无参数；读取尚未确认的请求，缺失返回 None，非法状态显式失败。"""
        if self.path.is_symlink():
            raise ValueError("回溯请求文件不能是符号链接")
        if not self.path.exists():
            return None
        row = json.loads(self.path.read_text(encoding="utf-8-sig"))
        if (not isinstance(row, dict) or not isinstance(row.get("id"), str)
                or len(row["id"]) != 32 or any(char not in "0123456789abcdef" for char in row["id"])
                or isinstance(row.get("days"), bool) or not isinstance(row.get("days"), int)
                or not 1 <= row["days"] <= 90 or not isinstance(row.get("fullScan"), bool)):
            raise ValueError("图谱回溯请求状态无效")
        return row

    def acknowledge(self, ident):
        """ident 为已完成的请求 ID；只有当前请求匹配才删除，返回是否确认。"""
        row = self.pending()
        if row is None or row["id"] != ident:
            return False
        self.path.unlink()
        return True
