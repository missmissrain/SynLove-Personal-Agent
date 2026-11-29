"""功能：定位并暴露终端库（SynLove-Terminal-PC）与后台库（SynLove-Backend-Service）代码目录。

实现：从主项目 config/terminalConnection.json 的 repositoryRoot 解析一次，缺省回退到同级
      terminal-pc；ensure_importable() 幂等把两个仓库根插入 sys.path，供跨仓库导入使用。
注册参数：root 为主项目根目录；可选 bridgePath 覆盖配置文件位置，默认 config/terminalConnection.json。
"""

import json
import sys
from pathlib import Path


class TerminalRepo:
    """跨仓库代码位置的唯一解析者，避免各模块各写一份 sys.path 拼接。"""

    def __init__(self, root, bridge_path=None):
        """root 为主项目根目录；bridge_path 为可选配置文件，缺省读 config/terminalConnection.json。"""
        self.root = Path(root).resolve()
        self.bridge_path = Path(bridge_path or (self.root / "config" / "terminalConnection.json"))
        self._bridge = None

    def bridge(self):
        """无参数；返回终端桥接配置字典（只读，含 repositoryRoot 与管理员令牌）。"""
        if self._bridge is None:
            if not self.bridge_path.is_file():
                raise FileNotFoundError("终端桥接配置不存在：" + str(self.bridge_path))
            self._bridge = json.loads(self.bridge_path.read_text(encoding="utf-8-sig"))
        return self._bridge

    def root_dir(self):
        """无参数；返回终端库根目录，相对路径按主项目目录解析。"""
        raw = self.bridge().get("repositoryRoot") or "../terminal-pc"
        candidate = Path(raw)
        return candidate if candidate.is_absolute() else (self.root / candidate).resolve()

    def backend_dir(self):
        """无参数；返回后台仓库根目录（与终端库同级）。"""
        return self.root_dir().parent / "backend-service"

    def ensure_importable(self):
        """无参数；幂等把终端库、后台库与本地依赖目录加入 sys.path，返回终端库根目录。"""
        repo = self.root_dir()
        for path in reversed([repo, self.backend_dir(), repo / "runtime" / "dependencies"]):
            if path.is_dir() and str(path) not in sys.path:
                sys.path.insert(0, str(path))
        return repo
