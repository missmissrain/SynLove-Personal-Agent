"""功能：为 Facts 管理单一观测工作进程。
实现：串行传递有界 JSON 请求，超时回收进程。
注册参数：root 为项目根，node 默认从 PATH 解析。
"""
import json
import os
from pathlib import Path
from queue import Empty, Queue
from threading import Lock, Thread

from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessSpec import ProcessSpec
from kernel.registry.ServiceCatalog import ServiceCatalog


class ObservationRuntime:
    """保留查询缓存与同步状态，失败时不重放写入。"""

    NAME = "facts-observation"
    LIMIT = 8 * 1024 * 1024

    def __init__(self, root, node="node", events=None, modelhub=None):
        """root 为数据与配置根，node 为可执行程序，events 为历史库；modelhub 为隔离测试覆盖地址。"""
        self.manager = ProcessManager(root)
        script = Path(__file__).with_name("ObservationWorker.mjs")
        command = [node, str(script), str(Path(root).resolve())]
        if events is not None:
            command.append(str(events))
        modelhub = modelhub or ServiceCatalog(root=root).get_service("modelhub")["baseURL"]
        env = dict(os.environ, SYNLOVE_MODELHUB_BASE_URL=modelhub)
        secret_file = Path(root) / "config" / "facts" / "ObservationSecrets.json"
        if secret_file.is_file():
            secrets = json.loads(secret_file.read_text(encoding="utf-8-sig"))
            if not isinstance(secrets, dict) or any(
                    not isinstance(name, str) or not isinstance(value, str)
                    for name, value in secrets.items()):
                raise ValueError("Facts 观测凭据必须是字符串映射")
            env.update(secrets)
        self.spec = ProcessSpec(self.NAME, command, env=env, pipe_io=True)
        self.lock = Lock()
        self.process = None
        self.closed = False

    @staticmethod
    def _read(process, replies):
        """process 为工作进程，replies 接收单行回复或 EOF。"""
        try:
            for line in iter(lambda: process.stdout.readline(ObservationRuntime.LIMIT + 1), b""):
                if len(line) > ObservationRuntime.LIMIT or not line.endswith(b"\n"):
                    break
                replies.put(line)
        finally:
            replies.put(None)

    def call(self, action, args):
        """action/args 为固定操作和参数；返回值或抛出可分类错误。"""
        payload = json.dumps({"action": action, "args": args}).encode("utf-8") + b"\n"
        if not self.lock.acquire(timeout=2):
            raise RuntimeError("观测工作进程繁忙")
        try:
            self._start()
            try:
                self.process.stdin.write(payload)
                self.process.stdin.flush()
                line = self.replies.get(timeout=20)
                result = json.loads(line) if line else None
                if not isinstance(result, dict):
                    raise RuntimeError("观测工作进程未返回有效结果")
            except (OSError, Empty, ValueError, RuntimeError) as error:
                self._close()
                raise RuntimeError("观测工作进程不可用") from error
        finally:
            self.lock.release()
        if "invalid" in result:
            raise ValueError(result["invalid"])
        if "value" not in result:
            raise RuntimeError("观测请求失败")
        return result["value"]

    def start(self):
        """无参数。预启动工作进程，以便控制台未打开时也进行同步。"""
        with self.lock:
            self._start()

    def _start(self):
        """无参数。在锁内建立或恢复唯一工作进程。"""
        if self.closed:
            raise RuntimeError("观测工作进程已关闭")
        if self.process is None or self.process.poll() is not None:
            self._close()
            self.process = self.manager.spawn(self.spec)
            self.replies = Queue()
            Thread(target=self._read, args=(self.process, self.replies), daemon=True).start()

    def close(self):
        """无参数。等待当前调用收尾并关闭工作进程。"""
        with self.lock:
            self.closed = True
            self._close()

    def _close(self):
        """无参数。先关闭输入以完成同步，再回收工作进程与管道。"""
        if self.process is not None:
            try:
                self.process.stdin.close()
            except OSError:
                pass
            if self.manager.wait(self.NAME, timeout=2) is None:
                self.manager.stop(self.NAME, tree=True)
            self.process.stdout.close()
            self.process = None
