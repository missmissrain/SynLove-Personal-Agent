"""功能：在控制台 HTTP 服务正常但 Electron 窗口退出时恢复桌面界面。
实现：从服务目录验证控制台身份，按本项目目录查询 Electron 进程；仅启动缺失的界面。
注册参数：项目根来自脚本位置；DSH_CONSOLE_HOUR_LIMIT 默认每小时最多启动四次。
"""
import io
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from facts.FactsClient import FactsClient
from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessSpec import ProcessSpec
from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.HttpJson import JsonHttpClient


if sys.stdout is not None:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
if sys.stderr is not None:
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

CONSOLE_DIR = ROOT / "console"
LOG_PATH = ROOT / "runtime" / "console-watch.log"
STATE_PATH = ROOT / "runtime" / "console-watch.json"
ELECTRON = CONSOLE_DIR / "node_modules" / "electron" / "dist" / "electron.exe"
HOUR_LIMIT = int(os.environ.get("DSH_CONSOLE_HOUR_LIMIT", "4"))
PROCESS_MANAGER = ProcessManager(ROOT)


def append_log(message):
    """message 为诊断文本；向本地看护日志追加带时间戳的记录。"""
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOG_PATH.open("a", encoding="utf-8") as handle:
        handle.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {message}\n")


def console_ready():
    """无参数；经服务目录验证独立控制台的健康响应与服务身份。"""
    url = ServiceCatalog(root=ROOT).health_url("console")
    if not url:
        raise RuntimeError("控制台健康地址未登记")
    try:
        value = JsonHttpClient(timeout=2).request_json("GET", url)
    except (OSError, ValueError, RuntimeError):
        return False
    return isinstance(value, dict) and value.get("ok") is True and value.get("service") == "console"


def electron_running():
    """无参数；按本项目控制台目录查询 Electron，避免把其他项目的窗口认成本项目。"""
    env = {**os.environ, "SYNLOVE_CONSOLE_DIR": str(CONSOLE_DIR).casefold()}
    script = (
        "$target=$env:SYNLOVE_CONSOLE_DIR; "
        "$rows=@(Get-CimInstance Win32_Process -Filter \"Name='electron.exe'\" | "
        "Where-Object { $_.CommandLine -and $_.CommandLine.ToLowerInvariant().Contains($target) }); "
        "Write-Output $rows.Count"
    )
    result = PROCESS_MANAGER.run(["powershell.exe", "-NoLogo", "-NoProfile", "-Command", script],
                                 env=env, timeout=15)
    if result.returncode != 0:
        raise RuntimeError("无法核实控制台窗口进程")
    lines = result.stdout.decode("utf-8", "replace").strip().splitlines()
    if not lines or not lines[-1].strip().isdigit():
        raise RuntimeError("控制台窗口进程查询回执无效")
    return int(lines[-1]) > 0


def recent_starts():
    """无参数；返回最近一小时的启动时间戳，损坏记录按空记录处理。"""
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        stamps = [float(item) for item in data.get("starts", [])]
    except (OSError, ValueError, TypeError):
        stamps = []
    now = time.time()
    return [stamp for stamp in stamps if now - stamp < 3600]


def record_start():
    """无参数；原子记录本次启动，供下轮看护限速。"""
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    path = STATE_PATH.with_suffix(".tmp")
    path.write_text(json.dumps({"starts": recent_starts() + [time.time()]}), encoding="utf-8")
    os.replace(path, STATE_PATH)


def start_console():
    """无参数；通过公共进程管理器启动本项目的 Electron 桌面界面。"""
    port = ServiceCatalog(root=ROOT).port("console")
    if type(port) is not int or not 1 <= port <= 65535:
        raise RuntimeError("控制台端口未在服务目录登记")
    env = {**os.environ, "CONSOLE_PORT": str(port)}
    return PROCESS_MANAGER.spawn(ProcessSpec(
        name="synlove-electron-watch", command=[str(ELECTRON), str(CONSOLE_DIR)],
        cwd=CONSOLE_DIR, env=env, log_path=LOG_PATH))


def main():
    """无参数；暂停或服务未就绪时不启动，窗口缺失时限速恢复。"""
    try:
        paused = FactsClient(root=ROOT).stack_status()["paused"]
    except (OSError, ValueError, RuntimeError):
        append_log("Facts暂不可用，跳过界面自动恢复")
        return 1
    if paused or not console_ready() or electron_running():
        return 0
    if not ELECTRON.exists():
        append_log("控制台服务正常，但 Electron 程序不存在")
        return 1
    stamps = recent_starts()
    if len(stamps) >= HOUR_LIMIT:
        append_log(f"控制台窗口缺失；最近一小时已启动 {len(stamps)} 次")
        return 0
    process = start_console()
    record_start()
    append_log(f"控制台窗口缺失，已启动 Electron pid={process.pid}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
