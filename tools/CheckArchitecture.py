"""功能：架构约束检查——基础设施只能从内核层调用，防止耦合回潮。

实现：扫描 Python 源码，按规则统计违规：sqlite3 只允许 kernel/storage；
     subprocess 只允许 kernel/process；urllib/requests 只允许 kernel/transport；
     channels不得引用kernel.storage，监听控制实现只允许proactive装配。只检查真实Python导入。
注册参数：root 为仓库根，命令行默认本仓库；发现违规返回 1，路径错误返回 2。
"""

import os
import ast
import argparse
import json
from pathlib import Path

RULES = [
    ("sqlite3", {"kernel/storage"}),
    ("subprocess", {"kernel/process"}),
    ("urllib", {"kernel/transport"}),
    ("requests", {"kernel/transport"}),
]
SKIP_DIRS = {".venv", ".venv-tts", ".venv-asr", "node_modules", "runtime", "备份", "vendor",
             "backend", "forks", "fork", "__pycache__", "console", "dist", "build", "models"}


class ArchitectureCheck:
    """只读扫描器；不修改文件，不启动服务。"""

    def __init__(self, root):
        """root 为仓库根目录。"""
        self.root = Path(root).resolve()
        if not self.root.is_dir():
            raise ValueError("检查根目录不存在或不是目录")

    def files(self):
        """无参数；返回需要检查的 py 文件列表。"""
        for current, dirs, names in os.walk(self.root, onerror=self._walk_error):
            dirs[:] = sorted(name for name in dirs if name not in SKIP_DIRS and not name.startswith("."))
            for name in sorted(names):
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
                tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=rel)
            except (OSError, UnicodeError, SyntaxError) as error:
                found.append((rel, "source:" + type(error).__name__, []))
                continue
            modules = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    modules.update(item.name for item in node.names)
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    modules.add(node.module or "")
                    modules.update((node.module + "." if node.module else "") + item.name
                                   for item in node.names)
            for label, allowed in RULES:
                if not any(rel.startswith(prefix + "/") for prefix in allowed) and any(
                        name == label or name.startswith(label + ".") for name in modules):
                    found.append((rel, label, sorted(allowed)))
            if rel.startswith("channels/") and any(
                    name == "kernel.storage" or name.startswith("kernel.storage.") for name in modules):
                found.append((rel, "channels->kernel.storage", ["kernel/transport"]))
            if not rel.startswith('proactive/') and any(
                    name == 'proactive.ListeningRouteService' or name.startswith(
                        'proactive.ListeningRouteService.') for name in modules):
                found.append((rel, 'cross-service->listening.control', ['proactive/ProactiveClient']))
            if not rel.startswith('proactive/') and any(
                    name in {'proactive.AudioRouteService', 'proactive.AudioRouteStore', 'proactive.AudioRoutePolicy'}
                    for name in modules):
                found.append((rel, 'cross-service->audio.decision', ['proactive/ProactiveClient']))
            if not rel.startswith("coreService/") and rel != "microServices/ServiceHost.py" and any(
                    name == "coreService.storage" or name.startswith("coreService.storage.") for name in modules):
                found.append((rel, "cross-service->core.storage", ["services/CoreTaskClient"]))
        return found

    @staticmethod
    def _walk_error(error):
        """error 为目录访问异常；向调用方显式报告，禁止将漏扫当作通过。"""
        raise error


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="只读检查 Python 基础设施导入边界")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    args = parser.parse_args()
    try:
        rows = ArchitectureCheck(args.root).violations()
    except (ValueError, OSError) as error:
        parser.exit(2, "架构检查失败：" + str(error) + "\n")
    print(json.dumps({"violations": rows, "count": len(rows)}, ensure_ascii=False, indent=2))
    raise SystemExit(1 if rows else 0)
