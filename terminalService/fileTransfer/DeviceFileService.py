"""设备文件服务：优先使用已绑定SSH，新增设备可直接使用既有签名中继传输。

注册参数config为私有SSH配置、client为终端管理员API、device_facts为在线状态查询函数。
只有真实心跳声明file.transfer的已启用设备才提供中继文件目标。
"""
from pathlib import Path
from terminalService.fileTransfer.FileTransferService import FileTransferService
from terminalService.fileTransfer.RelayFileEndpoint import RelayFileEndpoint
from terminalService.TerminalServerConfig import TerminalServerConfig


class DeviceFileService(FileTransferService):
    """将设备列表、文件能力和传输目标对齐，保持原SSH文件工具兼容。"""

    def __init__(self, config, client, *, device_facts, relay_root=None, server_root=None):
        """config/client 为连接设置，device_facts 查询事实快照，relay_root 启用纯中继模式，server_root 为服务根。"""
        if config is None and relay_root is None:
            raise ValueError("缺少终端传输配置")
        super().__init__(config)
        self.client = client
        self.device_facts = device_facts
        self.relay_only = relay_root is not None
        self.root = relay_root if self.relay_only else getattr(config, "root", None)
        self.server_config = TerminalServerConfig(server_root or Path(__file__).resolve().parents[2])

    def list_targets(self):
        """无参数；合并SSH与签名文件能力，离线设备如实标记，不输出认证信息。"""
        targets = [] if self.relay_only else super().list_targets()
        try:
            devices = self.device_facts()["devices"]
        except Exception:
            return targets
        for device in devices:
            if "file.transfer" in device.get("capabilities", []) and device.get("enabled"):
                targets.append({"target": device["id"], "deviceId": device["id"],
                    "description": device["name"], "transport": "signed-relay",
                    "enabled": True, "online": device.get("online", False), "connectionVerified": False})
        return targets

    def resolve_target(self, target):
        """target为设备ID或SSH别名；禁止绕过禁用SSH配置回落到其他设备。"""
        if target == "local":
            return target
        if not self.relay_only and self.server_config.path.is_file():
            host = self.server_config.read().get("hostDeviceId")
            if host and target == host:
                return "local"
        if not self.relay_only and target in self.config.read_config().get("targets", {}):
            return super().resolve_target(target)
        devices = self.device_facts()["devices"]
        device = next((item for item in devices if item["id"] == target), None)
        if device and device.get("enabled") and device.get("online") and "file.transfer" in device.get("capabilities", []):
            return "relay:" + target
        if self.relay_only:
            raise ValueError("目标未在线或未开放签名文件能力")
        return super().resolve_target(target)

    def connect_endpoint(self, stack, target, timeout):
        """stack/target/timeout沿用复制器；仅为已解析中继目标建立逻辑文件端点。"""
        if target.startswith("relay:"):
            config = self.server_config
            if config.path.is_file():
                devices = self.device_facts().get("devices", [])
                device = next((item for item in devices if item["id"] == target[6:]), {})
                if "file.stream" in device.get("capabilities", []):
                    from terminalService.fileTransfer.StreamFileClient import StreamFileClient
                    from terminalService.fileTransfer.StreamFileEndpoint import StreamFileEndpoint
                    client = StreamFileClient.from_repository(config.root,
                        device_info=lambda ident: self.lookup_device_info(ident))
                    stack.callback(client.close)
                    return StreamFileEndpoint(client, target[6:], timeout)
            return RelayFileEndpoint(self.client, target[6:], timeout)
        return super().connect_endpoint(stack, target, timeout)

    def lookup_device_info(self, device):
        """device为终端ID；经终端服务读取签名公钥，不打开设备清单数据库。"""
        value = self.client.request_json("GET", "/v1/device-identity/" + device)
        return value.get("device") or {}

    def transfer_file(self, source, source_path, target, target_path, overwrite=False, timeout_sec=180,
                      *, expected_size=None, expected_sha256=None):
        """设备和路径为源与目标；可指定交付摘要与长度，结果标记实际传输方式。"""
        result = super().transfer_file(source, source_path, target, target_path, overwrite, timeout_sec,
                                       expected_size=expected_size, expected_sha256=expected_sha256)
        if result["transport"] != "vps-binary-stream" and (
                result["source"].startswith("relay:") or result["target"].startswith("relay:")):
            result["transport"] = "signed-relay"
        result["source"] = result["source"].removeprefix("relay:")
        result["target"] = result["target"].removeprefix("relay:")
        config = self.server_config
        host = config.read().get("hostDeviceId") if config.path.is_file() else None
        if host:
            for key in ("source", "target"):
                if result[key] == "local":
                    result[key] = host
        root = self.root
        if root is not None and (Path(root) / "runtime/server").is_dir():
            from terminalService.fileTransfer.TransferHistory import TransferHistory
            try:
                TransferHistory(Path(root) / "runtime/server/transferHistory.sqlite").record_transfer(
                    source_path, result["source"], result["target"])
                result["historyRecorded"] = True
            except Exception:  # 历史记录是旁路，传输已完成时统一返回未记录状态。
                result["historyRecorded"] = False
        return result
