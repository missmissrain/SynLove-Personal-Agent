"""功能：按 Facts 同轮设备快照验证终端声明，深度模式才向设备派单。
实现：命令统一经 TerminalGateway；文件验证只请求终端服务所属的 HTTP 入口。
注册参数：root 为项目根，deep 默认 False，不读取主动服务私有配置。
"""

from facts.FactsClient import facts_client
from kernel.terminal.TerminalGateway import TerminalGateway
from kernel.terminal.TerminalArtifactClient import TerminalArtifactClient
from verification.ProbeResult import ProbeResult
from verification.ProbeRunner import ProbeRunner

TIANXUAN = "tianxuanLaptop"
ANDROID = "sonyXperia5III"


class TerminalProbe:
    """终端事实只读检查与显式深度验证。"""

    def __init__(self, root, deep=False):
        """root 为服务目录根；deep 允许命令、文件、动作与通知测试。"""
        self.root = root
        self.deep = deep
        self.gateway = TerminalGateway(root)
        self.snapshot = None

    def run(self, only=""):
        """only 为执行前筛选；同一轮选中案例共用一份惰性 Facts 快照。"""
        self.snapshot = None
        cases = [("terminal-devices", "终端", lambda: self._snapshot()[0]),
                 ("terminal-capabilities", "终端", self._capabilities),
                 ("terminal-file", "终端", self._file_case),
                 ("android-online", "安卓", self._android_online)]
        commands = [
            ("terminal-probe", "终端", TIANXUAN, "probe", {}, False, "device.probe"),
            ("terminal-cmd", "终端", TIANXUAN, "cmd", {"command": "ver", "timeoutSec": 10}, True, "shell.exec"),
            ("android-probe", "安卓", ANDROID, "probe", {}, False, "device.probe"),
            ("android-media", "安卓", ANDROID, "media.display", {"action": "status"}, False, "media.display"),
            ("android-avatar", "安卓", ANDROID, "avatar.action", {"action": "挥手", "durationMs": 1200}, False, "avatar.action"),
            ("android-route", "安卓", ANDROID, "audio.route", {}, False, "audio.route"),
            ("android-listening", "安卓", ANDROID, "listening_status", {}, False, "audio.capture"),
            ("android-notices", "安卓", ANDROID, "notices", {"action": "selftest"}, False, "notification.listen"),
            ("android-ota", "安卓", ANDROID, "update", {"action": "status"}, False, "update.install"),
        ]
        for ident, category, device, kind, params, nested, cap in commands:
            cases.append((ident, category, lambda i=ident, c=category, d=device, k=kind, p=params, n=nested, a=cap:
                          self._command(i, c, d, k, p, n, a)))
        return ProbeRunner.run(cases, only)

    def _snapshot(self):
        """无参数；首次选中设备案例时读取 Facts，其余案例复用，不自行推测在线。"""
        if self.snapshot is None:
            self.snapshot = self._devices()
        return self.snapshot

    def _devices(self):
        """无参数；保留设备未知状态，失败不回退清单库或私有文件。"""
        try:
            rows = facts_client(root=self.root).devices()["devices"]
            devices = {row["id"]: row for row in rows}
        except Exception as error:
            return ProbeResult("terminal-devices", "终端设备在线", False,
                               "设备状态待确认：" + type(error).__name__, category="终端"), {}
        online = {key: row.get("online") for key, row in devices.items()}
        return ProbeResult("terminal-devices", "终端设备在线", online.get(TIANXUAN) is True,
                           "；".join("%s=%s" % (key, state) for key, state in online.items()),
                           {"online": online}, category="终端"), devices

    def _ready(self, device, caps):
        """device 为固定目标，caps 为所需能力；仅接受 Facts 明确在线且能力满足的设备。"""
        row = self._snapshot()[1].get(device, {})
        return row.get("online") is True and all(cap in (row.get("capabilities") or []) for cap in caps)

    def _capabilities(self):
        """无参数；只读取同轮 Facts 中的声明，不向设备派单。"""
        need = ("coding.opencode", "file.stream", "music.play", "device.probe")
        ok = self._ready(TIANXUAN, need)
        return ProbeResult("terminal-capabilities", "天选能力声明", ok,
                           "在线且所需能力齐全" if ok else "设备状态或能力未满足", category="终端")

    def _android_online(self):
        """无参数；只确认 Facts 的安卓在线结论。"""
        ok = self._ready(ANDROID, ())
        return ProbeResult("android-online", "安卓终端在线保持", ok,
                           "在线" if ok else "离线或状态待确认", category="安卓")

    def _command(self, ident, category, device, kind, params, nested, cap):
        """ident/category 为案例；device/kind/params/nested 为命令；cap 为精确能力声明。"""
        if not self.deep or not self._ready(device, (cap,)):
            return ProbeResult(ident, ident, False, "需 --deep、设备在线及对应能力声明",
                               skipped=True, category=category)
        reply = self.gateway.dispatch(device, kind, params, nested=nested)
        ok = reply.get("ok") is True and not reply.get("pending") and not reply.get("error")
        if kind == "cmd":
            ok = ok and reply.get("exitCode") == 0
        return ProbeResult(ident, ident, ok, "已确认" if ok else "未取得成功回执",
                           {"ok": reply.get("ok"), "pending": bool(reply.get("pending")),
                            "exitCode": reply.get("exitCode")}, category=category)

    def _file_case(self):
        """无参数；只在深度模式使用设备临时目录，上传回读校验并清理本轮独占文件。"""
        if not self.deep or not self._ready(TIANXUAN, ("shell.exec", "file.stream")):
            return ProbeResult("terminal-file", "文件传输与完整性", False,
                               "需 --deep、在线设备及 shell.exec/file.stream", skipped=True, category="终端")
        reply = TerminalArtifactClient(self.root, gateway=self.gateway).probe_transfer(TIANXUAN)
        ok = reply.get("ok") is True and reply.get("cleaned") is True and not reply.get("pending")
        return ProbeResult("terminal-file", "文件传输与完整性", ok,
                           "服务已确认传输校验及清理" if ok else "未取得校验及清理确认",
                           {key: reply.get(key) for key in ("bytes", "sha256", "cleaned")}, category="终端")
