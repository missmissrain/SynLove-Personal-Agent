"""功能：微信编码命令的可取消异步执行与持久回执。
实现：复用 CodexExecutor 的唯一命令构造、ProcessManager 的进程生命周期，原子保存状态；
      服务重启后未确认的运行任务标记为 unknown，不重新提交或猜测结果。
注册参数：root 为项目根；executor 为共享编码执行器，manager 可注入进程管理器。
"""
import json
import re
import threading
import time
from pathlib import Path
from uuid import uuid4

from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessSpec import ProcessSpec


class CodingInteractiveJob:
    """编码插件内的交互任务生命周期与回执仓储。"""

    def __init__(self, root, executor, manager=None):
        """root 为状态根目录；executor 提供已校验命令；manager 负责单一进程树。"""
        self.root, self.executor = Path(root), executor
        self.home = self.root / "runtime/codingInteractive"
        self.home.mkdir(parents=True, exist_ok=True)
        self.manager = manager or ProcessManager(self.root)
        self.lock = threading.RLock()
        self.running = {}

    def start(self, engine, args):
        """engine/args 为编码引擎和工作区、会话、提示词；提交一次并返回持久 jobId。"""
        ident = args.get("jobId") or uuid4().hex
        self._valid_id(ident)
        path = self.home / (ident + ".json")
        with self.lock:
            if path.exists():
                prior = self._read(ident)
                if prior.get("engine") != engine:
                    raise ValueError("任务ID已由其他引擎占用")
                return self.status(ident)
            command, cwd = self.executor.build_command(engine, {
                **args, "action": args.get("operation") or "run"})
            timeout = min(3600, max(30, int(args.get("timeoutSec") or 1800)))
            record = {"ok": True, "jobId": ident, "engine": engine, "state": "starting",
                      "startedAt": time.time(), "timeoutSec": timeout,
                      "workspace": args.get("workspace"), "text": ""}
            self._save(record)
            name = "coding-" + ident
            log = self.home / (ident + ".log")
            try:
                self.manager.spawn(ProcessSpec(name, command, cwd=cwd,
                                               env=self.executor._environment(), log_path=log))
            except Exception as error:
                record.update(state="failed", error=str(error)[:400])
                self._save(record)
                raise
            record["state"] = "running"
            self._save(record)
            self.running[ident] = name
            threading.Thread(target=self._monitor, args=(ident, timeout), daemon=True).start()
            return record.copy()

    def status(self, ident):
        """ident 为持久 jobId；返回已确认终态或运行状态，重启后不重新执行。"""
        self._valid_id(ident)
        with self.lock:
            record = self._read(ident)
            if record["state"] in ("starting", "running") and ident not in self.running:
                record.update(state="unknown", error="服务重启后任务结果未确认；不会自动重放")
                self._save(record)
            return record.copy()

    def cancel(self, ident, engine):
        """ident/engine 为原任务标识和引擎；只终止本服务登记的进程树。"""
        self._valid_id(ident)
        with self.lock:
            record = self.status(ident)
            if record.get("engine") != engine:
                raise ValueError("任务引擎与取消入口不一致")
            if record["state"] not in ("starting", "running"):
                return record
            name = self.running.get(ident)
            if name is None:
                return self.status(ident)
            record.update(state="cancelling")
            self._save(record)
            stopped = self.manager.stop(name, tree=True)
            if not stopped:
                record.update(state="unknown", error="进程终止未确认，请核查原任务")
                self._save(record)
                return record.copy()
            record.update(state="cancelled", error="用户取消任务", finishedAt=time.time())
            self._save(record)
            self.running.pop(ident, None)
            return record.copy()

    def close(self):
        """无参数；插件服务退出时逐一终止本实例持有的任务，保留持久取消回执。"""
        for ident in list(self.running):
            try:
                self.cancel(ident, self._read(ident)["engine"])
            except Exception:
                with self.lock:
                    record = self._read(ident)
                    record.update(state="unknown", error="插件服务退出时进程终止未确认")
                    self._save(record)

    def _monitor(self, ident, timeout):
        """ident/timeout 为已启动任务及秒级上限；等待终态并读取最终答复。"""
        name = "coding-" + ident
        try:
            code = self.manager.wait(name, timeout=timeout)
        except Exception as error:
            with self.lock:
                record = self._read(ident)
                if record["state"] not in ("cancelled", "done", "failed"):
                    record.update(state="unknown", error="编码进程等待失败：" + str(error)[:200])
                    self._save(record)
                self.running.pop(ident, None)
            return
        stopped = True
        if code is None:
            stopped = self.manager.stop(name, tree=True)
        with self.lock:
            record = self._read(ident)
            if record["state"] == "cancelled":
                return
            if not stopped:
                record.update(state="unknown", error="超时后进程终止未确认，请核查原任务",
                              finishedAt=time.time())
                self._save(record)
                self.running.pop(ident, None)
                return
            try:
                text, thread, outcome_error = self._result(ident, record["engine"])
            except (OSError, ValueError) as error:
                text, thread, outcome_error = "", None, None
                record["error"] = "编码结果日志读取失败：" + str(error)[:200]
                code = code if code != 0 else 1
            if outcome_error:
                record["error"] = outcome_error
            record.update(ok=code == 0 and not outcome_error,
                          state="done" if code == 0 and not outcome_error else "failed", text=text,
                          exitCode=code, finishedAt=time.time())
            if code is None:
                record["error"] = "编码任务超时，进程已终止"
            if thread:
                record["threadId"] = thread
            self._save(record)
            self.running.pop(ident, None)

    def _result(self, ident, engine):
        """ident/engine 为已完成任务；从受管日志提取最终答复、Codex 会话编号和明确的执行失败。"""
        path = self.home / (ident + ".log")
        with path.open("rb") as source:
            source.seek(max(0, path.stat().st_size - 2_000_000))
            raw = source.read().decode("utf-8", "replace")
        raw = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", raw)
        if engine != "codex":
            return "\n".join(raw.splitlines()[-15:])[-8000:].strip(), None, None
        thread, answer = None, ""
        outcome_error = None
        completed_tools = set()
        for line in raw.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get("type") == "turn.failed":
                outcome_error = "Codex 回合执行失败"
            if event.get("type") == "thread.started":
                thread = event.get("thread_id") or thread
            if event.get("type") == "item.completed":
                item = event.get("item") or {}
                if not isinstance(item, dict):
                    continue
                if item.get("type") in ("command_execution", "file_change", "mcp_tool_call"):
                    status = item.get("status")
                    if status in ("completed", "failed"):
                        completed_tools.add(status)
                if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                    answer = item["text"]
        if completed_tools == {"failed"} and outcome_error is None:
            outcome_error = "Codex 的命令、文件修改或 MCP 工具调用均未成功"
        return (answer or raw[-8000:])[-8000:].strip(), thread, outcome_error

    def _read(self, ident):
        """ident 为已校验任务编号；读取持久回执，缺失时显式报错。"""
        return json.loads((self.home / (ident + ".json")).read_text(encoding="utf-8"))

    def _save(self, record):
        """record 为任务状态；用同目录原子替换回执。"""
        path = self.home / (record["jobId"] + ".json")
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        temp.replace(path)

    @staticmethod
    def _valid_id(ident):
        """ident 为调用方提供的任务编号；只接受完整十六进制 ID。"""
        if not isinstance(ident, str) or re.fullmatch(r"[0-9a-f]{32}", ident) is None:
            raise ValueError("编码任务ID无效")
