"""功能：以独立进程运行服务器终端与中继实例。
实现：独占启动锁、启动现有 TerminalRuntime，收到停止信号后统一释放节点和管理端口。
注册参数：--root 为个人代理项目根；必须存在 config/terminalConnection.json。
"""

import argparse
import signal
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kernel.process.ServiceLease import ServiceLease  # noqa: E402
from terminalService.TerminalRuntime import TerminalRuntime  # noqa: E402


class RunTerminalService:
    """终端服务进程入口；Core 不再持有终端线程。"""

    def __init__(self, root):
        """root 为项目根目录；进程运行期在该目录内保存独占锁。"""
        self.root = Path(root).resolve()
        self.stop = threading.Event()

    def run(self):
        """无参数；启动终端实例并阻塞至停止信号，最后释放全部资源。"""
        if not (self.root / "config/terminalConnection.json").is_file():
            raise FileNotFoundError("终端桥接配置不存在")
        lease = ServiceLease(self.root / "runtime/terminalService/service.lock").acquire()
        runtime = TerminalRuntime(self.root)
        try:
            if not runtime.start_runtime():
                raise RuntimeError("终端实例未启动")
            self.stop = runtime.stopped
            for kind in (signal.SIGINT, signal.SIGTERM):
                signal.signal(kind, lambda *_: self.stop.set())
            print("终端与中继服务已启动", flush=True)
            self.stop.wait()
            return 0
        finally:
            runtime.close_runtime()
            lease.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="启动 SynLove 终端与中继服务")
    parser.add_argument("--root", required=True)
    args = parser.parse_args()
    raise SystemExit(RunTerminalService(args.root).run())
