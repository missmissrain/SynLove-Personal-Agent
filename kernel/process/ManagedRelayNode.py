"""功能：统一持有 SynLove 出站 Node 的进程生命周期。
实现：校验显式入口、节点私有配置及能力白名单，使用 ProcessManager 启动、限次重启和回收。
注册参数：root 为服务根；entry/config 为 Node 脚本与配置；name 为进程身份；allowed 为该服务拥有的能力名集合；env_overrides/modes 默认空。
"""

import json
import os
import shutil
import time
from pathlib import Path

from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessSpec import ProcessSpec


class ManagedRelayNode:
    """持有一个出站节点的受管进程；业务能力仍由调用方服务限定。"""

    def __init__(self, root, entry, config, name, allowed, env_overrides=None, modes=None):
        """root 为服务根；entry/config 为显式文件；name 为进程名；allowed 为能力集合；env_overrides 为环境；modes 为能力允许的 worker 模式。"""
        self.root = Path(root).resolve()
        self.entry = Path(entry).resolve()
        self.config = Path(config).resolve()
        self.name = str(name)
        self.allowed = frozenset(allowed)
        self.env_overrides = dict(env_overrides or {})
        self.node = shutil.which("node")
        if not self.node or not self.entry.is_file() or not self.config.is_file():
            raise FileNotFoundError("出站节点的 Node、启动脚本或私有配置缺失")
        if not self.name or not self.name.replace("-", "").replace("_", "").isalnum() or not self.allowed:
            raise ValueError("出站节点进程身份或能力白名单无效")
        value = json.loads(self.config.read_text(encoding="utf-8-sig"))
        caps = value.get("capabilities") if isinstance(value, dict) else None
        workers = value.get("workers") if isinstance(value, dict) else None
        if not isinstance(caps, list) or not isinstance(workers, dict):
            raise ValueError("出站节点能力表或 worker 表无效")
        names = [row.get("name") for row in caps if isinstance(row, dict)]
        if (len(names) != len(caps) or any(not isinstance(item, str) or not item for item in names)
                or len(names) != len(set(names)) or not names or not set(names) <= self.allowed):
            raise ValueError("出站节点注册了服务不拥有的能力或重复能力")
        if set(workers) != set(names):
            raise ValueError("出站节点 worker 必须与已登记能力一一对应")
        if any(name not in workers or not isinstance(workers[name], dict) for name in names):
            raise ValueError("出站节点缺少对应能力的 worker")
        for cap, options in (modes or {}).items():
            if cap in names and workers[cap].get("mode") not in options:
                raise ValueError("出站节点 worker 模式不属于该服务：" + cap)
        self.process = ProcessManager(self.root, log_dir=self.root / "runtime/relayNodes")
        self.failures = 0
        self.last_start = 0.0
        self.last_failed_pid = None
        self.closed = False

    def _spec(self):
        """无参数；生成仅启动本实例 Node 脚本和配置的进程声明。"""
        env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "NODE_ENV": "production"}
        env.update(self.env_overrides)
        return ProcessSpec(self.name, [self.node, str(self.entry), "--config", str(self.config)],
                           cwd=self.entry.parents[2], env=env)

    def start(self):
        """无参数；启动或复用本实例已登记进程，返回 PID。"""
        if self.closed:
            raise RuntimeError("出站节点已关闭")
        pid = self.process.ensure(self._spec())
        self.last_start = time.monotonic()
        return pid

    def maintain(self):
        """无参数；每次实际进程退出只计一次失败，退避重启，持续崩溃显式报错。"""
        if self.closed:
            return {"running": False, "closed": True}
        state = self.process.status(self.name)
        if state["running"]:
            if time.monotonic() - self.last_start >= 60:
                self.failures = 0
            return state
        if state["pid"] != self.last_failed_pid:
            self.failures += 1
            self.last_failed_pid = state["pid"]
        if self.failures >= 5:
            raise RuntimeError("出站节点持续退出，请检查本服务日志")
        if time.monotonic() - self.last_start >= min(60, 2 ** self.failures):
            self.start()
        return self.process.status(self.name)

    def status(self):
        """无参数；返回本实例受管进程状态，不泄露节点令牌或私有配置。"""
        return self.process.status(self.name)

    def close(self):
        """无参数；只回收本实例启动的进程树。"""
        self.closed = True
        self.process.stop(self.name, timeout=10, tree=True)
