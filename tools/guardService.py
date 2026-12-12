"""链路兜底巡检：定时释放卡住的微信投递、清理死租约、检查 QQ 网关与 RSSHub。

背景：
- 微信入站协调器要等投递到终态才提交游标；一条卡在 routing 就能把后续消息全堵死
  （2026-10-28 实际发生过）。这里每 60 秒扫一次，把超时的非终态投递收尾。
- QQ 没有持久入站队列：网关挂了就收不到。这里检查网关 pid，异常时拉起整套栈。
- 日报依赖本机 RSSHub（1200）；挂了就顺手拉起来。
- 主动任务的业务时间和重试只归 Proactive，不在巡检器补跑。

用法：
    python tools\\guardService.py --loop        # 常驻（start_stack 自动拉起）
    python tools\\guardService.py --once        # 只巡检一次
"""

import argparse
import datetime
import hashlib
import json
import os
import socket
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from skills.store.durableFile import durableFile  # noqa: E402
from skills.store.runLock import runLock  # noqa: E402
from tools.PowerKeepAlive import PowerKeepAlive  # noqa: E402
from kernel.transport.HttpJson import JsonHttpClient, split_url  # noqa: E402
from kernel.registry.ServiceCatalog import ServiceCatalog  # noqa: E402
from facts.FactsClient import FactsClient

GUARD_STARTED_AT = time.time()
LOG = ROOT / "runtime" / "guard-service.log"
PID_FILE = ROOT / "runtime" / "guard.pid"


def service_catalog():
    """无参数；读取当前项目根的服务登记，避免守护器回到默认工作目录。"""
    from kernel.registry.ServiceCatalog import ServiceCatalog as Registry
    return Registry(root=ROOT)


# ── 语义级健康检查（2026-10-30 加）────────────────────────────────────────
# 事故复盘：harness 进程活着、QQ 网关 READY，但 preset 挂载失败，
# 每条消息都回"我这边刚才没处理成"。当时所有基于 pid/端口的巡检全部放过。
def harness_port() -> int:
    """无参数；读取 Core Harness Web 端口，环境变量可显式覆盖。"""
    override = os.environ.get("DSH_HARNESS_PORT")
    if override:
        return int(override)
    value = ServiceCatalog(root=ROOT).get_service("core").get("webURL")
    port = split_url(str(value or "")).port
    if port is None:
        raise RuntimeError("ServiceCatalog 未提供 Core Web 端口")
    return int(port)

_gemma_failures = 0         # Gemma 探活连续失败次数
_last_outbound_alert = 0.0  # 上次「推送失败」告警时间（1 小时去重）
_seen_inbound_failures: set[str] = set()   # 已告警过的入站失败（按 delivery_id 去重）
_SUPERVISOR = None                         # 自愈状态机（第一次用到时才建）
_POWER = PowerKeepAlive()

# 语义探针的最近结果：心跳要用它判断"链路到底能不能用"，
# 而不是只看"有没有抓到新失败"（没人发消息时永远抓不到）。
_health = {"preset_ok": None, "preset_detail": "", "preset_at": 0.0,
           "gemma_ok": None, "gemma_at": 0.0}

FILE_WRITER = durableFile()


def log(message):
    """写日志并打印（写不进去只降级，不抛异常——巡检自己不能因为日志崩掉）。"""
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}"
    print(line, flush=True)
    if not FILE_WRITER.append_line(LOG, line):
        print("[warn] 巡检日志主文件不可写，已转存降级副本", file=sys.stderr, flush=True)


def port_open(port):
    """端口是否可连。"""
    with socket.socket() as probe:
        probe.settimeout(1.0)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def check_rsshub():
    """无参数；请求插件服务管理 RSSHub，不导入插件内部运行时。"""
    try:
        from kernel.security.ServiceCredential import ServiceCredential
        config = service_catalog().get_service("plugins")
        client = JsonHttpClient(config["baseURL"], token=ServiceCredential.resolve_key(config), timeout=25)
        result = client.request_json("POST", "/v1/rsshub/ensure", {})
        state = result["state"]
        if state in ("started", "start_failed", "port_unhealthy"):
            log("RSSHub：" + state)
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        log("RSSHub 巡检失败：" + type(error).__name__)


def restart_stack(reason):
    """reason 为语义故障摘要；交给 Facts 守护统一裁决暂停、冷却和恢复。"""
    try:
        result = FactsClient(root=ROOT).request_stack_recovery(reason)
        log(f"整栈恢复请求：{result.get('note', '未知结果')}；原因={reason[:120]}")
    except (OSError, RuntimeError, ValueError) as error:
        log(f"整栈恢复请求失败：{type(error).__name__}")


def _halt_marker_active():
    """无参数；从 Facts 读取暂停结论，服务不可用时保守停止本轮巡检。"""
    try:
        return FactsClient(root=ROOT).stack_status()["paused"]
    except (OSError, RuntimeError, ValueError):
        log("整栈暂停结论不可用，本轮跳过恢复")
        return True


_NET_CACHE = {"at": 0.0, "ok": True}


def network_online(timeout: float = 3.0) -> bool:
    """参数 timeout 为单次连接超时秒数；用 TCP 443 探测出口是否连通，结果缓存 60 秒。"""
    now = time.time()
    if now - _NET_CACHE["at"] < 60:
        return bool(_NET_CACHE["ok"])
    target = [("223.5.5.5", 443), ("1.1.1.1", 443), ("www.baidu.com", 443)]
    ok = False
    for host, port in target:
        sock = socket.socket()
        sock.settimeout(timeout)
        try:
            sock.connect((host, port))
            ok = True
            break
        except OSError:
            continue
        finally:
            try:
                sock.close()
            except OSError:
                pass
    if now - _NET_CACHE["at"] >= 600 or _NET_CACHE["ok"] != ok:
        log(f"网络连通性检查：{'通' if ok else '不通'}（{int(now)}）")
    _NET_CACHE["at"] = now
    _NET_CACHE["ok"] = ok
    return ok

def check_channel_health():
    """通过 Facts HTTP 获取通道恢复依据，每轮最多触发一次整栈恢复。"""
    try:
        state = FactsClient(root=ROOT).channel("connections")
    except (OSError, ValueError, RuntimeError):
        return {}
    if not network_online():
        return state
    stalled = state.get("weixinStalledSince")
    if isinstance(stalled, (int, float)) and stalled >= GUARD_STARTED_AT:
        restart_stack(f"微信 ingress 静默 {int(time.time() - stalled)} 秒")
    elif state.get("qqRecovery"):
        restart_stack(state["qqRecovery"])
    return state


def check_gemma_alive():
    """无参数；先向 Models 查询默认模型，再探测本机 Gemma 的只读健康接口。"""
    global _gemma_failures
    try:
        from services.ModelHubGateway import ModelHubGateway
        from kernel.transport.ServiceClient import ServiceClient
        cfg = service_catalog().get_service("llm")
        if cfg["management"] == "external":
            _gemma_failures = 0
            return None  # 外部服务不归本机守护器管理，也不应显示假绿。
        try:
            default = ModelHubGateway(service_catalog().get_service("modelhub")).models().get("default") or {}
        except (OSError, ValueError, RuntimeError, KeyError, AttributeError) as error:
            log("模型配置服务暂不可用：" + type(error).__name__)
            _gemma_failures = 0
            return None
        if default.get("provider") != cfg.get("provider", "gemma-local"):
            _gemma_failures = 0
            return None  # 云端对话不依赖可选本地模型，不能因此重启微信/QQ。
        url = split_url(cfg["baseURL"])
        cfg["baseURL"] = f"{url.scheme}://{url.netloc}"
        cfg["timeoutSeconds"] = 10
        body, _ = ServiceClient(cfg).request(cfg.get("healthPath", "/health"), limit=65536)
        data = json.loads(body)
        if data.get("ok") is not True and data.get("status") != "ok":
            raise ValueError("模型服务健康检查失败")
    except Exception as error:  # noqa: BLE001
        _gemma_failures += 1
        log(f"Gemma 探活失败（第 {_gemma_failures} 次）：{error}")
        return False
    if _gemma_failures > 0:
        log(f"Gemma 探活恢复（之前连续失败 {_gemma_failures} 次）")
    _gemma_failures = 0
    return True


def check_semantic_health(channel_state):
    """channel_state 为 Facts 快照，汇总会话判定及模型探活。"""
    _health.update(channel_state.get("preset") or {
        "preset_ok": None, "preset_at": 0, "preset_detail": "事实服务暂不可用",
    })
    gemma_ok = check_gemma_alive()
    _health["gemma_ok"] = gemma_ok
    _health["gemma_at"] = time.time()
    if gemma_ok is False and _gemma_failures >= 2:
        restart_stack(f"Gemma 连续 {_gemma_failures} 次探活失败")


def check_outbound_health(channel_state, health):
    """channel_state 为通道快照，health 为事实服务发布的微信收发计数。"""
    global _last_outbound_alert
    inbound = health.get("inbound", 0)
    outbound = health.get("outbound", 0)
    failures = health.get("failures", [])
    if inbound > 0 and outbound == 0 and channel_state.get("turnInFlight") is False:
        log(f"疑似「收得到发不出」：30 分钟内入站 {inbound} 条，但零条出站")
        warn_owner("微信这边好像只进不出：最近 30 分钟收到消息但没有发出任何回复。")

    for reason, count in failures:
        if count < 3:
            continue
        if time.time() - _last_outbound_alert < 3600:
            return
        _last_outbound_alert = time.time()
        log(f"推送被平台拒绝 {count} 次，原因：{reason[:120]}")
        warn_owner(f"微信推送连续失败 {count} 次，平台给的原因是：{reason[:120]}")
        return


def check_inbound_failures(rows):
    """rows 为事实服务发布的微信终态失败列表。"""
    global _seen_inbound_failures
    for row in rows:
        delivery_id = str(row["delivery_id"])
        if delivery_id in _seen_inbound_failures:
            continue
        _seen_inbound_failures.add(delivery_id)
        reason = str(row["last_error"] or "")
        if "用户已取消" in reason:
            continue
        log(f"入站消息没处理成：{delivery_id[:36]} 原因={reason[:120]}")
        warn_owner(f"你刚才那条消息没处理成。原因：{reason[:100] or '未知'}（已记录，可稍后重发）")

    # 内存里的去重集合不能无限长
    if len(_seen_inbound_failures) > 500:
        _seen_inbound_failures = set(list(_seen_inbound_failures)[-200:])

    # received/routing 不等于注入成功；不再打印误导性的“全部已交给模型”。


def warn_owner(text):
    """用**另一条通道**把告警告诉主人（这里用 QQ；两条链路互为备份）。

    走 tools/qq_notify.py，失败只记日志——告警自己不能再抛异常。
    """
    try:
        # 统一告警去重，覆盖“有入站零出站”分支；落盘后重启守护也不会每分钟刷屏。
        state_file = ROOT / "runtime" / "guard-alert-state.json"
        state = FILE_WRITER.read_json(state_file)
        key = hashlib.sha256(str(text).encode("utf-8")).hexdigest()
        now = time.time()
        if now - float(state.get(key) or 0) < 3600:
            return
        state = {name: stamp for name, stamp in state.items()
                 if isinstance(stamp, (int, float)) and now - stamp < 86400}
        sys.path.insert(0, str(ROOT / "tools"))
        from qq_notify import send_qq_text_message  # noqa: PLC0415 —— 惰性导入，避免启动时强依赖
        result = send_qq_text_message(f"【链路告警】{text}")
        if result.get("ok") is not True or result.get("state") != "queued":
            raise RuntimeError("Channels 未确认告警入队")
        state[key] = now
        FILE_WRITER.write_text(state_file, json.dumps(state, ensure_ascii=False))
        log(f"告警已提交 Channels 队列：ok={result.get('ok')} state={result.get('state')}")
    except Exception as error:  # noqa: BLE001
        log(f"QQ 告警发送失败（可能两条链路都出问题了）：{error}")


def check_self_healing(failures):
    """failures 为事实服务的终态失败摘要，和语义健康一起交给自愈状态机。"""
    global _SUPERVISOR
    try:
        if _SUPERVISOR is None:
            sys.path.insert(0, str(ROOT / "tools"))
            from linkSupervisor import linkSupervisor  # noqa: PLC0415 —— 惰性导入
            _SUPERVISOR = linkSupervisor(ROOT)
        phase = _SUPERVISOR.tick(health=dict(_health), reported_failures=failures)
        if phase == "halted":
            log("自愈状态机已停机（需要人工介入），此后不再自动重启")
    except Exception as error:  # noqa: BLE001 —— 自愈自己不能把巡检带崩
        log(f"自愈状态机异常：{type(error).__name__}: {error}")


def guard_once():
    """跑一轮巡检。"""
    # 所有守护动作共享维护暂停，不能只在 restart_stack 内检查。
    paused = _halt_marker_active()
    _POWER.set_active(not paused and port_open(harness_port()))
    if paused:
        return
    process = _SUPERVISOR._repair.get("process") if _SUPERVISOR is not None else None
    if process is not None and process.poll() is None:
        return
    try:
        ledger = FactsClient(root=ROOT).maintain_weixin()
    except (OSError, RuntimeError, ValueError) as error:
        log(f"微信账本维护不可用：{error}")
        ledger = {}
    if ledger.get("released"):
        log(f"恢复卡住投递：{ledger['released']} 条")
    if any(ledger.get("outbox", {}).values()):
        log(f"出箱恢复结果 {ledger['outbox']}")
    if ledger.get("deadPid") is not None:
        log(f"清理死租约 pid={ledger['deadPid']}")
    check_rsshub()
    channel_state = check_channel_health()
    check_semantic_health(channel_state)
    check_outbound_health(channel_state, ledger.get("outboundHealth", {}))
    check_inbound_failures(ledger.get("inboundFailures", []))
    check_self_healing(ledger.get("recentFailures", []))


def main(argv=None):
    """入口。"""
    parser = argparse.ArgumentParser(description="链路兜底巡检")
    parser.add_argument("--once", action="store_true", help="只跑一次")
    parser.add_argument("--loop", action="store_true", help="常驻，每 60 秒一次")
    args = parser.parse_args(argv)

    if args.once or not args.loop:
        guard_once()
        return 0

    PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    log("兜底巡检启动：每 60 秒一次")
    try:
        while True:
            try:
                guard_once()
            except Exception as error:  # noqa: BLE001
                log(f"巡检异常：{type(error).__name__}: {error}")
            time.sleep(60)
    finally:
        _POWER.set_active(False)


if __name__ == "__main__":
    raise SystemExit(main())
