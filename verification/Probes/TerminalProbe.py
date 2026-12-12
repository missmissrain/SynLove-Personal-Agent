"""终端设备能力探测。

功能：通过终端服务确认设备在线、探针、命令执行、能力声明，以及安卓端只读能力。
注册参数：root 为仓库根，用于初始化统一终端网关。
"""

import io
import json
import os

from facts.FactsClient import facts_client
from kernel.terminal.TerminalGateway import TerminalGateway
from verification.ProbeResult import ProbeResult

TIANXUAN = "tianxuanLaptop"
ANDROID = "sonyXperia5III"


class TerminalProbe:
    """终端设备与安卓端能力。"""

    def __init__(self, root):
        """root 为仓库根，提供终端网关与文件探测配置。"""
        self.root = root
        self.gateway = TerminalGateway(root)

    def run(self):
        """无参数。用同一份设备事实决定探测目标及其能力。"""
        summary, devices = self._devices()
        online = {key: row["online"] for key, row in devices.items()}
        return [summary, *self._desktop_cases(online, devices.get(TIANXUAN, {}).get("capabilities") or []),
                self._file_case(online), *self._android_cases(online)]

    def _devices(self):
        """无参数。读取 Facts 设备快照，失败时返回明确的未知结论。"""
        try:
            rows = facts_client(root=self.root).devices()["devices"]
            devices = {row["id"]: row for row in rows if type(row.get("online")) is bool}
        except Exception as error:
            return ProbeResult("terminal-devices", "终端设备在线", False,
                               "设备状态待确认：" + type(error).__name__, category="终端"), {}
        online = {key: row["online"] for key, row in devices.items()}
        names = ["%s=%s" % (key, "在线" if state else "离线") for key, state in online.items()]
        return ProbeResult("terminal-devices", "终端设备在线", online.get(TIANXUAN, False),
                           "；".join(names), {"online": online}, category="终端"), devices

    def _file_case(self, online):
        """online 为设备在线字典；上传校验文件并用远端哈希核对，验证文件传输能力。"""
        import hashlib
        import tempfile
        import time as _time
        if not online.get(TIANXUAN):
            return ProbeResult("terminal-file", "文件传输", False, "设备离线或状态待确认", skipped=True, category="终端")
        try:
            config = json.loads(io.open(os.path.join(self.root, "config", "nightlyMaintenance.json"),
                                        encoding="utf-8-sig").read())
            inbox = (config.get("execution") or {}).get("primaryInbox") or ""
            payload = ("verify-%d\n" % int(_time.time())).encode("utf-8") * 12
            digest = hashlib.sha256(payload).hexdigest()
            temp = os.path.join(tempfile.gettempdir(), "verify-transfer.txt")
            io.open(temp, "wb").write(payload)
            target = inbox.rstrip("/") + "/verify-transfer.txt"
            from terminalService.TerminalArtifacts import TerminalArtifacts
            TerminalArtifacts(self.root).upload_file(TIANXUAN, temp, target)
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

    def _desktop_cases(self, online, caps):
        """online 为设备状态，caps 为同一快照里的能力列表。"""
        results = []
        if not online.get(TIANXUAN):
            results.append(ProbeResult("terminal-probe", "天选设备探针", False, "设备离线或状态待确认",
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
        need = ("coding.opencode", "file.stream", "music.play", "device.probe")
        missing = [item for item in need if item not in caps]
        results.append(ProbeResult("terminal-capabilities", "天选能力声明", not missing,
                                   "缺失=%s" % (missing or "无"), {"caps": caps[:12]}, category="终端"))
        return results

    def _android_cases(self, online):
        """online 为设备在线字典；返回安卓端只读能力结果。"""
        if not online.get(ANDROID):
            return [ProbeResult("android-online", "安卓终端在线保持", False,
                                "设备当前离线" if ANDROID in online else "设备状态待确认",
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
            kind = command["type"]
            if "params" in command:
                return self.gateway.dispatch(device, kind, command["params"], nested=True)
            return self.gateway.dispatch(device, kind, command)
        except (OSError, RuntimeError, ValueError) as error:
            return {"ok": False, "error": str(error)[:200]}
