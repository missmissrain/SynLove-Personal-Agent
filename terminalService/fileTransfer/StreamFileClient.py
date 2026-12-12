"""功能：由服务器签名文件请求，经现有VPS附件通道传原始字节并验证设备响应签名。

注册参数config为服务器私有配置；默认单窗口8MiB、总期限由复制器传入，不重放未知写请求。
"""
import hashlib
import json
import ssl
import time
import uuid
from pathlib import Path
from terminalConnection.security.DeviceIdentity import DeviceIdentity
from terminalConnection.transport.RelayHttpSession import RelayHttpSession
from terminalService.TerminalServerConfig import TerminalServerConfig


class StreamFileClient:
    """复用TLS和设备公钥，不给终端分发服务器私钥或增加公网端口。"""

    def __init__(self, config, *, device_info):
        """config提供固定VPS与服务器签名密钥，device_info读取终端服务身份；不会打印任何凭据。"""
        self.config = config
        if not callable(device_info):
            raise ValueError("缺少终端身份查询接口")
        self.device_info = device_info
        key = Path(config["keyPath"])
        if not key.is_file():
            raise ValueError("服务器签名身份不存在")
        self.identity = DeviceIdentity(key)
        context = ssl.create_default_context()
        if config.get("tlsCaFile"):
            context.load_verify_locations(cafile=config["tlsCaFile"])
        self.http = RelayHttpSession(config, context)

    @classmethod
    def from_repository(cls, root, *, device_info):
        """root 为主仓根；从终端服务的唯一私有配置入口读取签名身份。"""
        config = TerminalServerConfig(root).read()
        return cls(config, device_info=device_info)

    def close(self):
        """无参数；结束本次传输持有的HTTPS连接。"""
        self.http.close()

    def execute_file(self, device, args, data=b"", timeout=60):
        """device/args为已登记设备及文件动作，data独立上传；返回验签元数据与原始字节。"""
        if len(data) > 8 * 1024 * 1024:
            raise ValueError("文件窗口超过8MiB")
        deadline = time.monotonic() + timeout
        row = self.device_info(device)
        if not isinstance(row, dict) or not row.get("publicKey") or row.get("enabled") is not True:
            raise ValueError("目标设备没有有效在线身份")
        ident = uuid.uuid4().hex
        params = {**args}
        if data:
            params.update({"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        signed = self.identity.sign_envelope(device, {"op": "file.stream", "id": ident,
            "expiresAt": time.time() + min(timeout, 110), "params": params})
        direction = "read" if args.get("action") in ("stat", "list", "read", "capture") else "write"
        suffix = "." + direction if self.config.get("fileStreamDuplex") else ""
        body = {"capability": "terminal.file." + device + suffix, "input": signed, "timeoutMs": int(timeout * 1000)}
        key = None
        try:
            if data:
                boundary = "SynLove" + uuid.uuid4().hex
                parts = []
                # VPS multipart协议的input字段与JSON入口一致，包含input信封这一层。
                for name, value in (("capability", body["capability"]),
                                    ("input", json.dumps({"input": signed})),
                                    ("timeoutMs", str(body["timeoutMs"]))):
                    parts.append(("--" + boundary + '\r\nContent-Disposition: form-data; name="' +
                                  name + '"\r\n\r\n' + value + "\r\n").encode())
                parts.extend([("--" + boundary +
                    '\r\nContent-Disposition: form-data; name="file"; filename="chunk.bin"\r\n'
                    "Content-Type: application/octet-stream\r\n\r\n").encode(), data,
                    ("\r\n--" + boundary + "--\r\n").encode()])
                view = json.loads(self.http.request_data("POST", "/tasks", b"".join(parts),
                    "multipart/form-data; boundary=" + boundary, self.remaining_time(deadline)))
            else:
                view = self.http.request_json("POST", "/tasks", body, self.remaining_time(deadline))
            view = view.get("task", view)
            key = view["id"]
            while view["status"] not in ("done", "failed", "expired", "cancelled"):
                time.sleep(min(.05, self.remaining_time(deadline)))
                view = self.http.request_json("GET", "/tasks/" + key, timeout=self.remaining_time(deadline))
            if view["status"] != "done":
                raise OSError("VPS文件请求失败，任务编号：" + key)
            result = DeviceIdentity.verify_envelope(row["publicKey"], view["payload"], device)
            if result.get("requestId") != ident:
                raise ValueError("文件响应与请求不匹配")
            size = result.get("dataBytes")
            if type(size) is not int or not 0 <= size <= 8 * 1024 * 1024:
                raise ValueError("文件响应大小无效")
            raw = (self.http.request_data("GET", "/tasks/" + key + "/attachments/0",
                   timeout=self.remaining_time(deadline), limit=8 * 1024 * 1024) if size else b"")
            if len(raw) != size or hashlib.sha256(raw).hexdigest() != result.get("dataSha256"):
                raise ValueError("二进制附件摘要校验失败")
            return {**result, "rawData": raw}
        except (OSError, TimeoutError) as exc:
            raise OSError("文件数据请求未确认；请求编号：" + ident +
                          ("；VPS任务：" + key if key else "") + "；不要重复写入") from exc

    def remaining_time(self, deadline):
        """deadline为复制器总期限；限制单次网络等待不超过15秒。"""
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("文件数据通道超过期限")
        return min(15, left)
