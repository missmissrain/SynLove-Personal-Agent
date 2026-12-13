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

from kernel.process.ProcessLaunch import run_hidden, spawn_hidden


class ProcessManager:
    """全进程生命周期的唯一入口；调用方不再直接使用 subprocess。"""

    def __init__(self, root, log_dir=None):
        """root 为仓库根；log_dir 为日志目录，默认 runtime/kernel-logs。"""
        self.root = Path(root)
        self.log_dir = Path(log_dir or (self.root / "runtime" / "kernel-logs"))
        self._handles = {}

    def run(self, command, cwd=None, env=None, timeout=1700, shell=False, input_data=None, check=False):
        """command 为原生命令参数列表；cwd/env 为工作目录和环境；超时秒数默认1700；shell 控制命令解释器；input_data 为可选标准输入字节。

        check 为真时非零退出抛出带结果的进程异常；超时由运行器终止并回收子进程。
        """
        return run_hidden(command, cwd=str(cwd or self.root), env=env,
                          capture_output=True, timeout=timeout, shell=shell, input=input_data, check=check)

    def spawn(self, spec):
        """spec为进程声明；管道模式可将标准错误单独写所属日志，未登记日志时丢弃，均记录生命周期。"""
        log_path = Path(spec.log_path) if spec.log_path else self.log_dir / (spec.name + ".log")
        options = {"cwd": spec.cwd or str(self.root), "env": spec.env, "start_new_session": os.name != "nt"}
        if spec.pipe_io:
            if os.name == "nt":
                options["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            if spec.log_path:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                with log_path.open("ab") as handle:
                    process = spawn_hidden(spec.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           stderr=handle, **options)
            else:
                process = spawn_hidden(spec.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL, **options)
        else:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(log_path, "ab") as handle:
                process = spawn_hidden(spec.command, stdout=handle, stderr=handle, **options)
        self._handles[spec.name] = {"process": process, "started": time.time(),
                                    "log": "" if spec.pipe_io and not spec.log_path else str(log_path)}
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

    def wait(self, name, timeout=None):
        """name 为已启动进程，timeout 为等待秒数；超时返回 None 并让进程继续运行。"""
        process = self._handles[name]["process"]
        try:
            return process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return None

    def stop(self, name, timeout=10.0, tree=False):
        """name 为进程标识，timeout 为等待秒数，tree 为是否结束受管进程树；返回是否已结束。"""
        entry = self._handles.get(name)
        if not entry:
            return False
        process = entry["process"]
        if process.poll() is not None:
            return True
        try:
            if tree and os.name == "nt":
                self.run(["taskkill", "/f", "/t", "/pid", str(process.pid)], timeout=15, check=True)
            elif tree:
                os.killpg(process.pid, signal.SIGKILL)
            else:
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
