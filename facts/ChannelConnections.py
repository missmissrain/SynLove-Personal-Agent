"""读取通道连接证据。root 为项目目录，lease 和 alive 分别读取租约及检查进程。"""
import json
import os
import time
from datetime import datetime
from pathlib import Path

from services.RuntimePaths import RuntimePaths
from services.QqCredentials import QqCredentials
from kernel.storage.OperationRepository import OperationRepository
from facts.weixin.StateRpc import handle

PROBE_TYPES = {
    "qq.gateway": "qq", "qq.health": "qqHealth",
    "turn.begin": "turnStarted", "turn.start": "turnStarted",
    "turn.done": "turnFinished", "turn.end": "turnFinished",
    "poll.network_error": "weixinNetwork", "poll.long_poll_timeout": "weixinNetwork",
    "agent.created": "presetReady", "agent.resumed": "presetReady", "preset.reload_failed": "presetFailed",
}

class ChannelConnections:
    """在 Facts 内合并租约、网关进程与最近探针，向界面发布连接结论。"""

    def __init__(self, root, lease, alive, repository=None):
        """root 为项目路径，lease 读取租约，alive 检查进程，repository 为可选本地微信账本。"""
        self.root, self.lease, self.alive = Path(root), lease, alive
        self.repository = repository
        self.operations = OperationRepository(self.root / "runtime/facts/weixin-operations.sqlite") if repository else None
        self.paths = RuntimePaths(root)
        self.probe = Path(os.environ.get("DSH_WEIXIN_PROBE_LOG") or self.root / "runtime/weixin-probe.log")

    def state_rpc(self, key, message):
        """key 为请求 ID，message 为微信 RPC；重复请求返回原回执。"""
        prior = self.operations.begin(key, message)
        if prior is not None:
            return prior
        result = handle(message, self.repository)
        self.operations.finish(key, result)
        return {"id": key, "state": "done", "result": result}

    @staticmethod
    def _json(path):
        """path 为可选配置，只读取对象，不返回配置原文给客户端。"""
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return {}

    def _probe_rows(self):
        """读取最近 8 MiB 完整记录，并统一解析时间。"""
        with self.probe.open("rb") as stream:
            start = max(0, stream.seek(0, 2) - 8 * 1024 * 1024)
            stream.seek(start)
            lines = stream.read(8 * 1024 * 1024).split(b"\n")
        for line in lines[bool(start):-1]:
            try:
                row = json.loads(line)
                yield datetime.fromisoformat(row["at"].replace("Z", "+00:00")).timestamp(), row
            except (ValueError, TypeError, AttributeError, KeyError):
                continue

    def _evidence(self):
        """按时间选取各类探针的最近记录。"""
        latest = {}
        try:
            for stamp, row in self._probe_rows():
                event = str(row.get("event") or "")
                channels = [PROBE_TYPES[event]] if event in PROBE_TYPES else []
                if event in ("qq.handle_failed", "admin.failed") and any(
                    word in str(row.get("error") or "").lower() for word in ("preset", "failed to mount", "failed to load")
                ):
                    channels.append("presetFailed")
                if row.get("scope") == "ingress" and event.startswith("poll."):
                    channels.append("weixin")
                for channel in channels:
                    if stamp >= latest.get(channel, (0, None))[0]:
                        latest[channel] = (stamp, row)
        except OSError:
            pass
        return latest

    def audit(self, hours, include_probe):
        """hours 为统计窗口，include_probe 控制是否查询断连证据。"""
        since = time.time() - hours * 3600
        summary = (self.repository.audit_delivery(int(since * 1000)) if self.repository
                   else {"total": 0, "status": {}, "failures": [], "oldest": None, "newest": None})
        return {"summary": summary, "gaps": self._probe_gaps(since) if include_probe else []}

    def _probe_gaps(self, since) -> list[str]:
        """从探针日志里找链路中断的证据（QQ 网关断开、微信长轮询停摆）。

        since 为起始秒数。返回人读的描述列表（空表示没发现异常）。
        """
        if not self.probe.is_file():
            return ["探针日志不存在，无法判断链路有没有停过"]

        findings = []
        last_poll = 0.0
        recycle = 0          # 平台要求的正常保活重连（op=7，每小时一次）
        abnormal = 0         # 非预期的断开（网络错误、1006 等）
        pending_recycle = False

        for ts, record in self._probe_rows():
            if ts < since:
                continue
            event = str(record.get("event") or "")
            if event.startswith("poll."):
                if last_poll:
                    gap = ts - last_poll
                    if gap > 600:                     # 长轮询正常 20 秒一次，超过 10 分钟就是停过
                        findings.append(
                            f"{datetime.fromtimestamp(last_poll).strftime('%H:%M:%S')} → "
                            f"{datetime.fromtimestamp(ts).strftime('%H:%M:%S')} 微信长轮询停了 {gap / 60:.0f} 分钟")
                last_poll = ts
            elif event == "qq.gateway":
                data = record.get("data")
                if not isinstance(data, dict):
                    continue
                message = str(data.get("message") or "")
                if "op=7" in message:
                    pending_recycle = True            # 平台主动要求重连，属于正常保活
                    continue
                if "断开" in message or "失败" in message:
                    if pending_recycle:
                        recycle += 1
                        pending_recycle = False
                    else:
                        abnormal += 1

        if abnormal:
            findings.append(f"QQ 网关**异常**断开 {abnormal} 次（不是平台保活，断线期间平台不补发，那段时间可能漏消息）")
        if recycle:
            findings.append(f"（参考）QQ 网关正常保活重连 {recycle} 次 —— 平台每小时要求一次，属正常，不算漏消息）")
        if last_poll and time.time() - last_poll > 300:
            findings.append(f"微信长轮询已经 {int(time.time() - last_poll)} 秒没有动静（链路可能停摆）")
        return findings


    def _preset(self, evidence, now):
        """evidence 为最近探针，now 为当前秒数。返回会话建立能力的事实。"""
        good_at, good = evidence.get("presetReady", (0, {}))
        bad_at, bad = evidence.get("presetFailed", (0, {}))
        try:
            injected_at = (self.repository.latest_injected_at() or 0) / 1000 if self.repository else 0
        except (OSError, RuntimeError, ValueError):
            injected_at = 0
        if injected_at > good_at:
            good_at, good = injected_at, {"event": "最近一条入站已交给模型"}
        if bad_at > good_at:
            return {"preset_ok": False, "preset_at": bad_at,
                    "preset_detail": f"{bad['event']}（{datetime.fromtimestamp(bad_at):%m-%d %H:%M}）"}
        if good_at and now - good_at < 6 * 3600:
            return {"preset_ok": True, "preset_at": good_at,
                    "preset_detail": f"{good['event']}（{datetime.fromtimestamp(good_at):%m-%d %H:%M}）"}
        return {"preset_ok": None, "preset_at": good_at, "preset_detail": "最近 6 小时没有可验证的入站"}

    def _qq_recovery(self, pid, health, now):
        """pid 为网关登记进程，health 为协议心跳，now 为当前秒数。"""
        if pid is None:
            return ""
        reported = health.get("pid")
        try:
            current = now * 1000 <= float(health.get("expires_at") or 0) + 60000
        except (TypeError, ValueError):
            current = False
        if self.alive(pid):
            return "QQ 协议心跳已过期" if reported == pid and not current else ""
        if current and isinstance(reported, int) and self.alive(reported):
            return ""
        return f"QQ 网关进程不在（pid={pid}）"

    def maintain_weixin(self, cleanup=None, preview=False):
        """cleanup 指定非终态或调试数据清理，preview 只统计。缺省执行例行维护。"""
        repository = self.repository
        if repository is None or not repository.database.path.is_file():
            return {}
        if cleanup == "nonterminal":
            terminal = ("sent", "injected", "failed_terminal", "done", "delivered", "failed")
            return repository.clear_nonterminal(terminal, delete=not preview)
        if cleanup == "debug":
            return repository.reset_debug_state(delete=not preview)
        dead_pid = None
        with repository.session(initialize=False) as state:
            lease = state.get_lease()
            live = lease and self.alive(int(lease.get("pid") or 0))
            if lease and not live:
                state.release_lease(lease["owner_id"])
                dead_pid = lease.get("pid")
        if cleanup == "startup":
            return {"released": 0 if live else repository.close_interrupted_routing(), "deadPid": dead_pid}
        now = int(time.time() * 1000)
        self.operations.expire_results(time.time() - 7 * 86400)
        released = repository.release_stuck_deliveries(now - 600000, "stuck before injection (guard retry)")
        outbox = repository.reset_outbox(now - 300000, now - 1800000)
        return {"released": len(released), "outbox": outbox, "deadPid": dead_pid,
                "outboundHealth": repository.outbound_health(now),
                "recentFailures": repository.recent_failures(now - 1800000),
                "inboundFailures": [
                    {"delivery_id": row["delivery_id"], "last_error": row["last_error"]}
                    for row in repository.recent_deliveries(now - 1800000)
                    if row["status"] == "failed_terminal"
                ]}

    def state_diagnostics(self):
        """返回本服务所属微信账本的诊断快照。"""
        if self.repository is None:
            raise FileNotFoundError("微信账本未配置")
        return self.repository.diagnostics()

    def set_notification_preference(self, target, enabled):
        """target 为编码工具，enabled 为微信完成通知开关。"""
        if target not in ("codex", "opencode") or type(enabled) is not bool:
            raise ValueError("无效通知设置")
        if self.repository is None or not self.repository.database.path.is_file():
            raise FileNotFoundError("微信状态库尚未初始化")
        with self.repository.session(initialize=False) as state:
            state.set_meta("notify." + target, "1" if enabled else "0")
        return {"ok": True}

    def snapshot(self):
        """返回微信鉴权与轮询结论、QQ 网关连接结论，不暴露底层记录。"""
        secrets = self._json(self.root / "config/secrets.json")
        config = self._json(self.root / "config/modelConfig.json")
        observed = self.lease()
        lease = observed or {}
        now = time.time()
        start = (lease.get("process_started_at") or 0) / 1000
        age = now - (lease.get("heartbeat_at") or 0) / 1000
        live = 0 <= age < 90 and self.alive(lease.get("pid"))
        evidence = self._evidence()
        wx, qq = "unknown", "unknown"
        if not ((secrets.get("weixin") or {}).get("token") or (config.get("weixin") or {}).get("token")):
            wx = "unconfigured"
        elif observed is not None and not live:
            wx = "offline"
        elif live and "weixin" in evidence:
            stamp, row = evidence["weixin"]
            if stamp >= start and 0 <= now - stamp < 120:
                event = row["event"]
                wx = "reconnecting"
                if event in ("poll.session_timeout", "poll.auth_required"):
                    wx = "auth"
                if event in ("poll.idle", "poll.messages", "poll.long_poll_timeout"):
                    wx = "connected"
        try:
            pid = int(self.paths.qq_lock.read_text(encoding="utf-8").strip())
        except FileNotFoundError:
            pid = None
        except (OSError, ValueError):
            pid = 0
        health = evidence.get("qqHealth", (0, {}))[1].get("data") or {}
        recovery = self._qq_recovery(pid, health if isinstance(health, dict) else {}, now)
        try:
            configured = bool(QqCredentials(self.root).read())
        except (OSError, ValueError):
            configured = None
        if configured is False:
            qq = "unconfigured"
        elif configured and not self.alive(pid):
            qq = "offline"
        elif configured and live and pid == lease.get("pid") and "qq" in evidence:
            stamp, row = evidence["qq"]
            if start <= stamp <= now:
                message = str((row.get("data") or {}).get("message", ""))
                qq = "connected" if message == "gateway READY" or any(
                    word in message for word in ("心跳已确认", "已连接")) else "reconnecting"
        last_poll = evidence.get("weixin", (0, None))[0]
        last_network = evidence.get("weixinNetwork", (0, None))[0]
        stalled = last_poll if last_poll and now - last_poll > 300 and now - last_network >= 900 else None
        began = evidence.get("turnStarted", (0, None))[0]
        ended = evidence.get("turnFinished", (0, None))[0]
        return {"weixin": wx, "qq": qq, "qqRecovery": recovery, "weixinStalledSince": stalled,
                "turnInFlight": began > ended and 0 <= now - began <= 45 * 60,
                "preset": self._preset(evidence, now)}
