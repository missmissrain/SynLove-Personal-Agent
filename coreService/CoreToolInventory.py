"""Core 工具安装与说明目录。

功能：读取 Harness 自带工具说明、当前 profile 已安装包及源码中声明的工具。
实现：固定扫描三个受控源码目录和官方工具说明，不接受控制台提供文件路径。
注册参数：root 为主项目根；DSH_HOME 默认 root/runtime/dsh。
"""

import os
import re
from pathlib import Path


class CoreToolInventory:
    """向控制台提供当前 Harness 工具目录的只读投影。"""

    def __init__(self, root):
        """root 为主项目根；定位固定的 Harness 和 profile 目录。"""
        self.root = Path(root)
        self.harness = self.root / "backend"
        self.home = Path(os.environ.get("DSH_HOME") or self.root / "runtime" / "dsh")

    def read(self):
        """无参数；返回官方说明、源码工具声明和已安装包名称。"""
        catalog = self.read_catalog()
        own = self.scan_sources()
        profile = self.home / "profiles" / "node_modules" / "@deepseek-ai"
        installed = sorted(path.name for path in profile.iterdir()) if profile.is_dir() else []
        return {"ok": True, "service": "core", "protocol": 1, "catalog": catalog,
                "own": own, "installed": installed}

    def read_catalog(self):
        """无参数；从官方工具说明提取包、工具名和首段说明。"""
        path = self.harness / "docs" / "tool-catalog.zh.md"
        packages, tools = {}, {}
        lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
        for line in lines:
            row = re.match(r"\|\s*`(@deepseek-ai/[A-Za-z0-9-]+)`\s*\|(.+)$", line)
            if not row:
                continue
            cells = [cell.strip() for cell in row[2].split("|")]
            names = re.findall(r"`([A-Za-z0-9_]+)`", cells[0] if cells else "")
            summary = cells[-1] if cells else ""
            packages[row[1]] = {"tools": names, "summary": "" if summary == "-" else summary}
        current = None
        for line in lines:
            heading = re.match(r"###\s+`?([A-Za-z0-9_]+)`?\s*$", line)
            if heading:
                current = heading[1]
                continue
            if current is None:
                continue
            value = line.strip()
            if not value:
                continue
            if value.startswith(("#", "|", "```", "<")):
                current = None
                continue
            tools[current] = value
            current = None
        return {"packages": packages, "tools": tools, "path": str(path)}

    def scan_sources(self):
        """无参数；在固定三个插件源码目录内扫描工具声明，跳过构建产物。"""
        packages, tools = {}, {}
        roots = ("webhook-weixin", "tool-codex", "tool-opencode")
        expression = re.compile(r"name:\s*'([a-z][a-z0-9_]*)',\s*\n\s*description:\s*\[?\s*\n?\s*'([^']+)'" )
        for name in roots:
            root = self.harness / "packages" / "webhook" / name / "src"
            if not root.is_dir():
                continue
            for path in root.rglob("*.ts"):
                if "node_modules" in path.parts or "lib" in path.parts:
                    continue
                try:
                    source = path.read_text(encoding="utf-8")
                except OSError:
                    continue
                declared = []
                for match in expression.finditer(source):
                    tool, summary = match.groups()
                    if tool not in declared:
                        declared.append(tool)
                    tools.setdefault(tool, summary.strip())
                if declared:
                    key = "/" + path.parent.relative_to(self.harness).as_posix()
                    bucket = packages.setdefault(key, {"tools": [], "summary": ""})
                    bucket["tools"].extend(tool for tool in declared if tool not in bucket["tools"])
        return {"packages": packages, "tools": tools}
