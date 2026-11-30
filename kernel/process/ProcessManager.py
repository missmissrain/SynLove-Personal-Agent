"""功能：进程的统一唤起、记录、停止与状态查询。

实现：只通过本类创建子进程，统一隐藏窗口、重定向日志、记录 PID 与启动时间；
     停止按 PID 精确结束，不用通配符杀进程，避免误伤其他服务。
注册参数：root 为仓库根；log_dir 为日志目录（默认 runtime/kernel-logs）。
"""

import os
import signal
import subprocess
import time
from pathlib import Path

from kernel.process.ProcessLaunch import spawn_hidden


class ProcessSpec:
    """一条进程声明：名称、命令、工作目录、环境与日志。"""

    def __init__(self, name, command, cwd=None, env=None, log_path=None):
        """name 为唯一标识；command 为参数列表；cwd/env/log_path 可省略。"""
        self.name = str(name)
        self.command = list(command)
        self.cwd = str(cwd) if cwd else None
        self.env = dict(env) if env else None
        self.log_path = str(log_path) if log_path else None


class ProcessManager:
    """全进程生命周期的唯一入口；调用方不再直接使用 subprocess。"""

    def __init__(self, root, log_dir=None):
        """root 为仓库根；log_dir 为日志目录，默认 runtime/kernel-logs。"""
        self.root = Path(root)
        self.log_dir = Path(log_dir or (self.root / "runtime" / "kernel-logs"))
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._handles = {}

    def spawn(self, spec):
        """spec 为 ProcessSpec；启动并记录句柄，返回 Popen。"""
        log_path = Path(spec.log_path) if spec.log_path else self.log_dir / (spec.name + ".log")
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(log_path, "ab")
        process = spawn_hidden(spec.command, cwd=spec.cwd or str(self.root), env=spec.env,
                               stdout=handle, stderr=handle, start_new_session=os.name != "nt")
        self._handles[spec.name] = {"process": process, "started": time.time(),
                                    "log": str(log_path)}
        return process

    def ensure(self, spec):
        """spec 为 ProcessSpec；已在运行则复用，否则启动。"""
        state = self.status(spec.name)
        if state["running"]:
            return state["pid"]
        return self.spawn(spec).pid

    def status(self, name):
        """name 为进程标识；返回 {running, pid, uptime, log}。"""
        entry = self._handles.get(name)
        if not entry:
            return {"running": False, "pid": None, "uptime": 0.0, "log": ""}
        process = entry["process"]
        running = process.poll() is None
        return {"running": running, "pid": process.pid,
                "uptime": round(time.time() - entry["started"], 1) if running else 0.0,
                "log": entry["log"]}

    def stop(self, name, timeout=10.0):
        """name 为进程标识；先礼后兵，超时强杀，返回是否已结束。"""
        entry = self._handles.get(name)
        if not entry:
            return False
        process = entry["process"]
        if process.poll() is not None:
            return True
        try:
            process.terminate()
            process.wait(timeout=timeout)
        except Exception:  # noqa: BLE001
            try:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/f", "/pid", str(process.pid)],
                                   capture_output=True, timeout=15)
                else:
                    os.kill(process.pid, signal.SIGKILL)
            except Exception:  # noqa: BLE001
                pass
        return process.poll() is not None

    def stop_all(self):
        """无参数；按启动顺序逆序停止，返回 {名称: 是否结束}。"""
        return {name: self.stop(name) for name in reversed(list(self._handles))}
