"""功能：为控制台提供受限的终端管理转发。
实现：只允许固定管理动作，设备调用统一经过 kernel.terminal.TerminalGateway。
注册参数：root 为主项目根；终端私有令牌仍由共享网关装配，默认不连接设备。
"""

import re
from pathlib import Path

from kernel.terminal.TerminalGateway import TerminalGateway


class CoreTerminalAdmin:
    """Core 仅负责鉴权后的固定接口转发，不保存设备清单或在线状态。"""

    GET = {"devices": "/v1/devices", "health": "/v1/health",
           "types": "/v1/deviceTypes"}
    POST = {"device": "/v1/device", "pair": "/v1/pair",
            "reserve": "/v1/device/reserve", "command": "/v1/commands"}

    def __init__(self, root, gateway=None):
        """root 为主项目根；gateway 可注入隔离测试替身。"""
        self.root = Path(root)
        self.gateway = gateway or TerminalGateway(root)

    def request(self, method, kind, body=None, key=None):
        """method/kind 指定固定操作；body 为终端参数；key 只用于已提交命令查询。"""
        if kind == "configuration" and method == "GET":
            return {"ok": True, "configured": (self.root / "config/terminalConnection.json").is_file()}
        if method == "GET" and kind == "result":
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", key):
                raise ValueError("命令编号无效")
            path = "/v1/commands/" + key
        elif method == "GET" and kind in self.GET:
            path = self.GET[kind]
        elif method == "POST" and kind in self.POST:
            if not isinstance(body, dict):
                raise ValueError("终端请求必须为对象")
            if kind == "command":
                command = body.get("command")
                if (not isinstance(body.get("deviceId"), str) or not body["deviceId"].strip()
                        or not isinstance(command, dict) or command != {"type": "probe"}):
                    raise ValueError("控制台只允许提交设备探活")
            path = self.POST[kind]
        else:
            raise ValueError("未知终端管理动作")
        return self.gateway.client().request_json(method, path, body)
