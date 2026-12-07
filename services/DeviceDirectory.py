"""功能：查询终端设备清单与在线状态的唯一入口。

实现：读取 config/terminalConnection.json 的 adminURL 与 adminToken，向设备管理端口
      GET /v1/devices；统一走 kernel.transport.HttpJson.JsonHttpClient，禁止调用方自行拼 URL 或读令牌。
      失败返回空集合，不回落去读 devices.json 快照，也不缓存设备状态。
注册参数：root 为仓库根目录；可选 bridge_path 覆盖配置文件；timeout 为单次请求秒数（默认 5）。
"""

import json
from pathlib import Path

from kernel.transport.HttpJson import JsonHttpClient


class DeviceDirectory:
    """设备清单的只读查询者；不写库、不缓存、不复制设备状态。"""

    def __init__(self, root, bridge_path=None, timeout=5.0):
        """root 为仓库根目录；bridge_path 为可选桥接配置；timeout 为请求超时秒数。"""
        self.root = Path(root).resolve()
        self.bridge_path = Path(bridge_path or (self.root / "config" / "terminalConnection.json"))
        self.timeout = float(timeout)
        self._bridge = None

    def bridge(self):
        """无参数；返回终端桥接配置（只读），含 adminURL 与 adminToken。"""
        if self._bridge is None:
            if not self.bridge_path.is_file():
                raise FileNotFoundError("终端桥接配置不存在：" + str(self.bridge_path))
            self._bridge = json.loads(self.bridge_path.read_text(encoding="utf-8-sig"))
        return self._bridge

    def _client(self):
        """无参数；按桥接配置构造统一 HTTP 客户端。"""
        bridge = self.bridge()
        base = str(bridge.get("adminURL") or "http://127.0.0.1:17864").rstrip("/")
        return JsonHttpClient(base=base, token=str(bridge.get("adminToken") or ""),
                              timeout=self.timeout)

    def list_devices(self):
        """无参数；返回设备字典列表；接口不可达时返回空列表（配置缺失仍按错误抛出）。"""
        client = self._client()
        try:
            payload = client.request_json("GET", "/v1/devices")
        except Exception:  # noqa: BLE001
            return []
        devices = payload.get("devices") if isinstance(payload, dict) else None
        return [row for row in (devices or []) if isinstance(row, dict)]

    def online_ids(self):
        """无参数；返回在线设备 ID 集合。"""
        return {str(row.get("id")) for row in self.list_devices() if row.get("online")}
