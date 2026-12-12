"""功能：编码插件的本机会话目录查询与会话标识校验。
实现：只读取所属 CLI 的会话索引，不启动进程，不猜测跨工作区会话。
注册参数：无；Codex 会话根由 CODEX_HOME 指定，默认用户目录下的 .codex。
"""
import os
import re
from pathlib import Path


class CodingSessionCatalog:
    """编码插件的只读会话目录。"""

    def codex_sessions(self, limit=10):
        """limit 为返回条数；按修改时间列出 Codex 会话标识和大小。"""
        root = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "sessions"
        if not root.exists():
            return "(没有找到 Codex 会话目录)"
        files = sorted(root.rglob("rollout-*.jsonl"), key=lambda file: file.stat().st_mtime, reverse=True)
        lines = []
        for file in files[:max(1, min(int(limit), 100))]:
            match = re.search(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", file.name, re.I)
            lines.append(f"- {match.group(0) if match else file.name}   {file.stat().st_size // 1024}KB")
        return "\n".join(lines) or "(没有会话记录)"

    @staticmethod
    def listed(text, session):
        """text 为 CLI 会话列表文本，session 为完整 ID；仅接受空白边界完整匹配。"""
        return re.search(r"(?:^|\s)" + re.escape(session) + r"(?=\s|$)", text) is not None
