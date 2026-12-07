"""功能：向终端下发指令的唯一出口。

实现：解析终端库路径（TerminalRepo）、构造 TerminalApiClient、统一超时与错误语义；
     业务模块只描述"给哪台设备发什么指令"，不再自行拼配置路径或处理确认逻辑。
注册参数：root 为仓库根；timeout 默认45秒；client 可指定已装配的终端传输。
"""

from pathlib import Path

from services.TerminalRepo import TerminalRepo


class TerminalGateway:
    """设备指令的唯一入口；只做协议封装，不做业务判断。"""

    def __init__(self, root, timeout=45, client=None):
        """root 为仓库根；timeout 为默认等待秒数；client 为可选终端管理客户端。"""
        self.root = Path(root).resolve()
        self.timeout = int(timeout)
        self._client = client

    def client(self):
        """无参数；懒加载 TerminalApiClient（先确保终端库可导入）。"""
        if self._client is None:
            repo = TerminalRepo(self.root)
            repo.ensure_importable()
            from terminalConnection.client.TerminalApiClient import TerminalApiClient
            self._client = TerminalApiClient(str(repo.bridge_path))
        return self._client

    def enqueue(self, device, kind, params=None, **metadata):
        """device/kind/params 为目标与动作；metadata 为指令 ID、有效期等外层字段。"""
        command = {**metadata, "type": kind, "params": dict(params or {})}
        return self.client().request_json("POST", "/v1/commands",
                                          {"deviceId": device, "command": command})["id"]

    def command_result(self, key):
        """key 为已入队指令 ID；只查询该指令的持久回执。"""
        return self.client().request_json("GET", "/v1/commands/" + key)

    def dispatch(self, device, kind, params=None, wait_seconds=None, nested=False):
        """device 为设备 ID；kind 为指令类型；params 为参数字典；返回真实回执。

        nested 为 PC 文件及作业协议启用嵌套参数；默认保留旧终端的扁平参数。
        """
        command = {"type": kind, "params": dict(params or {})} if nested else {**(params or {}), "type": kind}
        try:
            reply = self.client().execute_command(device, command,
                                                  wait_seconds=self.timeout if wait_seconds is None
                                                  else wait_seconds)
        except Exception as error:  # noqa: BLE001
            raise RuntimeError("终端指令失败 device=%s kind=%s：%s" % (device, kind, error)) from error
        if not isinstance(reply, dict):
            raise RuntimeError("终端回执格式无效 device=%s kind=%s" % (device, kind))
        return reply

    def devices(self):
        """无参数；返回设备清单字典列表。"""
        from services.DeviceDirectory import DeviceDirectory
        return DeviceDirectory(self.root).list_devices()

    def online(self):
        """无参数；返回在线设备 ID 集合。"""
        return {str(row.get("id")) for row in self.devices() if row.get("online")}
