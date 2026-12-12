"""功能：通过终端服务查询服务器本机可信 CLI 候选。

实现：只调用统一 TerminalGateway，不导入设备仓源码或自行读取终端桥接配置。
注册参数：root 为主项目根；显式 SYNLOVE_<NAME>_BIN 环境覆盖仍可用于隔离工具。
"""
import os
from pathlib import Path

from kernel.terminal.TerminalGateway import TerminalGateway


class SoftwareCommandResolver:
    """为维护任务提供本机真实CLI路径。"""

    def __init__(self, root):
        """root 为项目根；用于装配统一终端指令客户端。"""
        self.root = Path(root)

    def resolve_command(self, name):
        """name为软件名；只返回可信CLI候选，找不到抛异常，不把GUI当CLI。"""
        configured = os.environ.get("SYNLOVE_" + name.upper() + "_BIN")
        if configured and Path(configured).is_file():
            return str(Path(configured))
        gateway = TerminalGateway(self.root, timeout=35)
        health = gateway.client().request_json("GET", "/v1/health")
        device = health.get("hostDeviceId")
        if (health.get("protocol") != "synlove-terminal-v1" or
                not isinstance(device, str) or not device):
            raise RuntimeError("服务器本机终端身份无效")
        result = gateway.dispatch(device, "software", {"name": name}, nested=True)
        if result.get("ok") is not True or not isinstance(result.get("candidates"), list):
            raise RuntimeError("终端软件查询失败：" + str(result.get("error") or "回执无效"))
        for row in result.get("candidates", []):
            path = Path(row["path"])
            if path.suffix.lower() not in (".exe", ".cmd", ".bat", ""):
                continue
            if row["source"] == "registry:Uninstall":
                continue
            if name == "opencode" and path.stem.lower() == "opencode-cli":
                return str(path)
            if path.stem.lower() == name:
                if name == "codex" and "openai" in str(path).lower() and "bin" not in [p.lower() for p in path.parts]:
                    continue
                return str(path)
        raise RuntimeError("软件定位未找到CLI：" + name)
