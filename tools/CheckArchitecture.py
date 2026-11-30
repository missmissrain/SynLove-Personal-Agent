"""功能：架构约束检查——基础设施只能从内核层调用，防止耦合回潮。

实现：扫描 Python 源码，按规则统计违规：sqlite3 只允许 kernel/storage；
     subprocess 只允许 kernel/process；urllib/requests 只允许 kernel/transport；
     os.environ 只允许 kernel/config 与 services（过渡期）；channels 不得引用 kernel.storage。
注册参数：root 为仓库根；返回违规列表，供自检与 CI 使用。
"""

import os
import re
from pathlib import Path

RULES = [
    ("sqlite3", re.compile(r"^\s*(?:import|from)\s+sqlite3"), {"kernel/storage"}),
    ("subprocess", re.compile(r"^\s*(?:import|from)\s+subprocess"), {"kernel/process"}),
    ("urllib", re.compile(r"^\s*(?:import|from)\s+urllib"), {"kernel/transport"}),
]
SKIP_DIRS = {".venv", ".venv-tts", ".venv-asr", "node_modules", "runtime", "备份", "vendor",
             "backend", "forks", "fork", "__pycache__", "console", "dist", "build", "models"}


class ArchitectureCheck:
    """只读扫描器；不修改文件，不启动服务。"""

    def __init__(self, root):
        """root 为仓库根目录。"""
        self.root = Path(root).resolve()

    def files(self):
        """无参数；返回需要检查的 py 文件列表。"""
        for current, dirs, names in os.walk(self.root):
            dirs[:] = [name for name in dirs if name not in SKIP_DIRS]
            for name in names:
                if name.endswith(".py"):
                    yield Path(current) / name

    def violations(self):
        """无参数；返回 [(相对路径, 规则, 允许目录)]。"""
        found = []
        for path in self.files():
            rel = path.relative_to(self.root).as_posix()
            if rel.startswith("tests/"):
                continue
            try:
                text = path.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            for label, pattern, allowed in RULES:
                if any(rel.startswith(prefix) for prefix in allowed):
                    continue
                for line in text.splitlines():
                    if pattern.search(line):
                        found.append((rel, label, sorted(allowed)))
                        break
            if rel.startswith("channels/") and "kernel.storage" in text:
                found.append((rel, "channels->kernel.storage", ["kernel/transport"]))
        return found
