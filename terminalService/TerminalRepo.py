"""功能：解析终端设备仓库的资产根目录。

实现：从主项目 config/terminalConnection.json 解析设备侧资产根目录。
      终端服务本身使用公共 kernel 运行时，不再把设备仓库注入服务进程。
注册参数：root 为主项目根目录；可选 bridgePath 覆盖配置文件位置，默认 config/terminalConnection.json。
"""

import json
from pathlib import Path


class TerminalRepo:
    """从终端桥接配置解析资产位置，不改变 Python 模块搜索路径。"""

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
        raw = self.bridge().get("repositoryRoot")
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("终端桥接缺少 repositoryRoot")
        candidate = Path(raw)
        repo = candidate.resolve() if candidate.is_absolute() else (self.root / candidate).resolve()
        if not repo.is_dir():
            raise FileNotFoundError("设备侧终端仓库不可用：" + str(repo))
        return repo
