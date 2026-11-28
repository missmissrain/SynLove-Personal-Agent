"""终端设备能力探测。

功能：通过终端服务确认设备在线、探针、命令执行、能力声明，以及安卓端只读能力。
注册参数：root 为仓库根，http 为 HttpProbe，settings 含 terminalConnectionConfig 路径。
默认参数：无。
"""

import io
import json
import os
import sys

from verification.ProbeResult import ProbeResult

TIANXUAN = "tianxuanLaptop"
ANDROID = "sonyXperia5III"


class TerminalProbe:
    """终端设备与安卓端能力。"""

    def __init__(self, root, http, settings):
        """root 为仓库根；http 为 HttpProbe；settings 提供终端连接配置路径。"""
        self.root = root
        self.http = http
        self.settings = settings
        self.client = self._build_client()

    def _build_client(self):
        """无参数；用现有 terminalConnection.json 构造客户端，不复制任何凭据状态。"""
        repo = os.path.join(os.path.dirname(self.root), "terminal-pc")
        if os.path.isdir(repo):
            sys.path.insert(0, repo)
        from terminalConnection.client.TerminalApiClient import TerminalApiClient
        return TerminalApiClient(os.path.join(self.root, "config", "terminalConnection.json"))

    def run(self):
        """无参数；返回终端类 ProbeResult 列表。"""
        results = []
        devices = self._devices()
        results.append(devices[0])
        online = devices[1]
        results.extend(self._desktop_cases(online))
        results.append(self._file_case(online))
        results.extend(self._android_cases(online))
        return results

    def _devices(self):
        """无参数；返回 (设备总览结果, {设备id: 是否在线})。"""
        try:
            data = self.client.request_json("GET", "/v1/devices")
        except Exception as error:  # noqa: BLE001
            return ProbeResult("terminal-devices", "终端设备在线", False,
                               "%s: %s" % (type(error).__name__, str(error)[:160]), category="终端"), {}
        value = data.get("value", data)
        items = value.get("devices", value) if isinstance(value, dict) else value
        online = {item.get("id"): bool(item.get("online")) for item in items}
        names = ["%s=%s" % (item.get("id"), "在线" if item.get("online") else "离线") for item in items]
        ok = online.get(TIANXUAN, False)
        result = ProbeResult("terminal-devices", "终端设备在线", ok, "；".join(names),
                             {"online": online}, category="终端")
        return result, online

    def _file_case(self, online):
        """online 为设备在线字典；上传校验文件并用远端哈希核对，验证文件传输能力。"""
        import hashlib
        import tempfile
        import time as _time
        if not online.get(TIANXUAN):
            return ProbeResult("terminal-file", "文件传输", False, "设备离线", skipped=True, category="终端")
        try:
            config = json.loads(io.open(os.path.join(self.root, "config", "nightlyMaintenance.json"),
                                        encoding="utf-8-sig").read())
            inbox = (config.get("execution") or {}).get("primaryInbox") or ""
            payload = ("verify-%d\n" % int(_time.time())).encode("utf-8") * 12
            digest = hashlib.sha256(payload).hexdigest()
            temp = os.path.join(tempfile.gettempdir(), "verify-transfer.txt")
            io.open(temp, "wb").write(payload)
            target = inbox.rstrip("/") + "/verify-transfer.txt"
            from maintenance.CodexDispatcher import CodexDispatcher
            CodexDispatcher(self.root, config.get("execution") or {}).upload_file(TIANXUAN, temp, target)
            windows_path = target.replace("/", "\\")
            reply = self._call(TIANXUAN, {"type": "cmd", "params": {
                "command": 'certutil -hashfile "%s" SHA256' % windows_path, "timeoutSec": 30}})
            stdout = str(reply.get("stdout") or "")
            ok = digest in stdout.replace(" ", "").lower()
            return ProbeResult("terminal-file", "文件传输与完整性", ok,
                               "上传 %d 字节；哈希%s" % (len(payload), "一致" if ok else "未核对上"),
                               {"target": target, "stdout": stdout[:160]}, category="终端")
        except Exception as error:  # noqa: BLE001
            return ProbeResult("terminal-file", "文件传输与完整性", False,
                               "%s: %s" % (type(error).__name__, str(error)[:160]), category="终端")

    def _desktop_cases(self, online):
        """online 为设备在线字典；返回天选笔记本的探针、命令与能力声明结果。"""
        results = []
        if not online.get(TIANXUAN):
            results.append(ProbeResult("terminal-probe", "天选设备探针", False, "设备离线",
                                       skipped=True, category="终端"))
            return results
        reply = self._call(TIANXUAN, {"type": "probe"})
        results.append(ProbeResult("terminal-probe", "天选设备探针", bool(reply.get("ok")),
                                   "ok=%s platform=%s" % (reply.get("ok"), reply.get("platform")),
                                   {"reply": json.dumps(reply, ensure_ascii=False)[:220]}, category="终端"))
        reply = self._call(TIANXUAN, {"type": "cmd", "params": {"command": "ver", "timeoutSec": 10}})
        results.append(ProbeResult("terminal-cmd", "天选命令执行", reply.get("exitCode") == 0,
                                   "exitCode=%s" % reply.get("exitCode"),
                                   {"reply": json.dumps(reply, ensure_ascii=False)[:220]}, category="终端"))
        caps = self._capabilities(TIANXUAN)
        need = ("coding.opencode", "file.stream", "music.play", "device.probe")
        missing = [item for item in need if item not in caps]
        results.append(ProbeResult("terminal-capabilities", "天选能力声明", not missing,
                                   "缺失=%s" % (missing or "无"), {"caps": caps[:12]}, category="终端"))
        return results

    def _capabilities(self, device):
        """device 为设备 id；返回该设备声明的能力列表。"""
        try:
            data = self.client.request_json("GET", "/v1/devices")
        except Exception:
            return []
        value = data.get("value", data)
        items = value.get("devices", value) if isinstance(value, dict) else value
        for item in items:
            if item.get("id") == device:
                caps = item.get("capabilities") or []
                return json.loads(caps) if isinstance(caps, str) else caps
        return []

    def _android_cases(self, online):
        """online 为设备在线字典；返回安卓端只读能力结果。"""
        if not online.get(ANDROID):
            return [ProbeResult("android-online", "安卓终端在线保持", False,
                                "设备当前离线（前台服务未心跳），见 devices.sqlite lastSeen",
                                category="安卓")]
        results = [ProbeResult("android-online", "安卓终端在线保持", True, "在线", category="安卓")]
        cases = (
            ("android-probe", "安卓设备探针", {"type": "probe"},
             lambda reply: reply.get("ok") is True),
            ("android-media", "安卓媒体状态查询", {"type": "media.display", "action": "status"},
             lambda reply: reply.get("ok") is True),
            ("android-avatar", "安卓头像动作", {"type": "avatar.action", "action": "挥手", "durationMs": 1200},
             lambda reply: reply.get("ok") is True),
            ("android-route", "安卓音频路由查询", {"type": "audio.route"},
             lambda reply: reply.get("ok") is True),
            ("android-listening", "安卓语音监听状态", {"type": "listening_status"},
             lambda reply: reply.get("ok") is True),
            ("android-notices", "安卓通知中继", {"type": "notices", "action": "selftest"},
             lambda reply: reply.get("ok") is True),
            ("android-ota", "安卓 OTA 状态", {"type": "update", "action": "status"},
             lambda reply: reply.get("ok") is True),
        )
        for case_id, title, command, judge in cases:
            reply = self._call(ANDROID, command)
            offline = "离线" in str(reply.get("error") or "") or "pending" in str(reply).lower()
            ok = judge(reply) and not offline
            # 设备刚掉线时命令停在队列里，这是环境条件不是能力损坏；标为未验证并保留原因。
            results.append(ProbeResult(case_id, title, ok,
                                       json.dumps(reply, ensure_ascii=False)[:180],
                                       {"reply": json.dumps(reply, ensure_ascii=False)[:260]},
                                       skipped=offline, category="安卓"))
        return results

    def _call(self, device, command):
        """device 为设备 id，command 为命令体；返回回执字典，异常时返回错误字典。"""
        try:
            reply = self.client.execute_command(device, command, wait_seconds=45)
            return reply if isinstance(reply, dict) else {"ok": False, "reply": str(reply)[:200]}
        except Exception as error:  # noqa: BLE001
            body = ""
            if hasattr(error, "read"):
                try:
                    body = error.read().decode("utf-8", "replace")[:200]
                except Exception:
                    body = ""
            return {"ok": False, "error": "%s: %s %s" % (type(error).__name__, str(error)[:120], body)}
