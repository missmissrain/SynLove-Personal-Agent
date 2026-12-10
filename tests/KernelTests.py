"""功能：内核五层的契约测试——存储、仓储、进程、服务目录、终端网关。

注册参数：无；使用临时库、临时目录与桩对象，不访问网络、不启动真实终端。
"""

import sys
import json
import os
import ctypes
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessSpec import ProcessSpec
from kernel.process.ProcessLaunch import spawn_piped
from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.storage.Repository import Repository
from kernel.storage.SqlDatabase import SqlDatabase
from kernel.terminal.TerminalGateway import TerminalGateway
from kernel.transport.HttpJson import JsonHttpClient as LegacyClient
from kernel.transport.HttpJson import JsonHttpClient as KernelClient


class SqlStorageTests(unittest.TestCase):
    """连接、事务、只读与仓储原语。"""

    def test_migrate_and_repository_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = SqlDatabase(Path(tmp) / "kernel.sqlite")
            database.migrate(["CREATE TABLE IF NOT EXISTS items (id TEXT PRIMARY KEY, value TEXT)"])
            repository = Repository(database)
            repository.execute("INSERT INTO items (id, value) VALUES (?, ?)", ("a", "1"))
            self.assertEqual(repository.scalar("SELECT value FROM items WHERE id=?", ("a",)), "1")
            self.assertEqual(repository.query("SELECT id, value FROM items"), [{"id": "a", "value": "1"}])

    def test_read_only_rejects_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "kernel.sqlite"
            SqlDatabase(path).migrate(["CREATE TABLE IF NOT EXISTS t (id TEXT)"])
            with self.assertRaises(Exception):
                with SqlDatabase(path, read_only=True).session() as connection:
                    connection.execute("INSERT INTO t (id) VALUES ('x')")

    def test_transaction_rolls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = SqlDatabase(Path(tmp) / "kernel.sqlite")
            database.migrate(["CREATE TABLE IF NOT EXISTS t (id TEXT)"])
            with self.assertRaises(RuntimeError):
                with database.session() as connection:
                    connection.execute("INSERT INTO t (id) VALUES ('x')")
                    raise RuntimeError("boom")
            self.assertEqual(Repository(database).query("SELECT id FROM t"), [])


class ProcessManagerTests(unittest.TestCase):
    """进程唤起、状态与停止。"""

    def test_log_closed_after_launch_failure(self):
        """无参数；启动失败也关闭父进程日志，不登记虚假的运行状态。"""
        with tempfile.TemporaryDirectory() as tmp:
            manager = ProcessManager(tmp)
            handles = []
            def fail(*args, **kwargs):
                """args 为启动参数，kwargs 含日志句柄；模拟创建进程失败。"""
                handles.append(kwargs["stdout"])
                raise OSError("launch failed")
            with patch("kernel.process.ProcessManager.spawn_hidden", side_effect=fail):
                with self.assertRaises(OSError):
                    manager.spawn(ProcessSpec("broken", ["missing"]))
            self.assertTrue(handles[0].closed)
            self.assertFalse(manager.status("broken")["running"])

    def test_empty_environment_values_survive_restore(self):
        """无参数；环境恢复后的空 Git 配置值能传给同步和后台子进程。"""
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
                "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.proxy", "GIT_CONFIG_VALUE_0": ""}):
            with patch.dict(os.environ, {"SYNLOVE_ENV_FIXTURE": "temporary"}):
                pass
            manager = ProcessManager(tmp)
            result = manager.run(["git", "init", "-q", str(Path(tmp) / "sync")], timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            process = manager.spawn(ProcessSpec("git-init", ["git", "init", "-q", str(Path(tmp) / "async")]))
            self.assertEqual(process.wait(timeout=10), 0)

    def test_spawn_piped_keeps_stderr_for_owned_player(self):
        """无参数；受控播放器启动器保留标准错误管道且不显示控制台窗口。"""
        process = spawn_piped([sys.executable, "-X", "utf8", "-c",
                               "import sys;sys.stderr.write('progress\\n')"])
        try:
            self.assertEqual(process.wait(timeout=10), 0)
            self.assertIn(b"progress", process.stderr.read())
        finally:
            if process.stderr:
                process.stderr.close()

    def test_binary_input_is_forwarded_without_stdin_conflict(self):
        """无参数；显式输入字节由子进程 stdin 收到，不与默认 DEVNULL 冲突。"""
        with tempfile.TemporaryDirectory() as tmp:
            raw = '中文输入'.encode('utf-8') + b'\x00\xff'
            result = ProcessManager(tmp).run(
                [sys.executable, '-X', 'utf8', '-c',
                 'import sys;sys.stdout.buffer.write(sys.stdin.buffer.read())'], input_data=raw, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, raw)

    def test_child_writes_after_parent_log_closed(self):
        """无参数；父日志关闭后真实子进程仍可写日志，退出后可正常读取。"""
        with tempfile.TemporaryDirectory() as tmp:
            manager = ProcessManager(tmp)
            process = manager.spawn(ProcessSpec("writer", [sys.executable, "-c", "print('ok')"]))
            self.assertEqual(process.wait(timeout=10), 0)
            self.assertEqual(Path(manager.status("writer")["log"]).read_text().strip(), "ok")

    def test_spawn_status_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = ProcessManager(tmp)
            spec = ProcessSpec("sleeper", [sys.executable, "-c", "import time; time.sleep(5)"])
            manager.spawn(spec)
            self.assertTrue(manager.status("sleeper")["running"])
            self.assertTrue(manager.stop("sleeper", timeout=5))
            self.assertFalse(manager.status("sleeper")["running"])

    def test_managed_pipe_preserves_binary_io(self):
        """无参数；受管双向管道能传递中文、零字节和非UTF8内容，子进程完成后可回收句柄。"""
        with tempfile.TemporaryDirectory() as tmp:
            manager = ProcessManager(tmp)
            process = manager.spawn(ProcessSpec('pipe', [sys.executable, '-c',
                'import sys;sys.stdout.buffer.write(sys.stdin.buffer.read())'], pipe_io=True))
            raw = '中文管道'.encode('utf-8') + b'\x00\xff'
            try:
                output, _ = process.communicate(raw, timeout=5)
                self.assertEqual(output, raw)
                self.assertEqual(manager.wait('pipe', 1), 0)
                self.assertFalse(manager.status('pipe')['running'])
            finally:
                manager.stop('pipe', tree=True)
                process.stdin.close()
                process.stdout.close()

    def test_managed_pipe_stop_kills_child_tree(self):
        """无参数；管道进程派生的子进程随父进程一起停止，不留下后台任务。"""
        with tempfile.TemporaryDirectory() as tmp:
            manager = ProcessManager(tmp)
            script = 'import subprocess,sys,time;p=subprocess.Popen([sys.executable,"-c","import time;time.sleep(30)"]);print(p.pid,flush=True);time.sleep(30)'
            process = manager.spawn(ProcessSpec('tree', [sys.executable, '-c', script], pipe_io=True))
            try:
                pid = int(process.stdout.readline())
                self.assertTrue(manager.stop('tree', tree=True))
                deadline = time.monotonic() + 5
                while self._running(pid) and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertFalse(self._running(pid))
            finally:
                manager.stop('tree', tree=True)
                process.stdin.close()
                process.stdout.close()

    @staticmethod
    def _running(pid):
        """pid 为测试子进程编号；用只读系统查询判断其是否仍运行，不发送Windows信号。"""
        if os.name == 'nt':
            api = ctypes.WinDLL('kernel32', use_last_error=True)
            api.OpenProcess.restype = ctypes.c_void_p
            api.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
            api.CloseHandle.argtypes = [ctypes.c_void_p]
            handle = api.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                return bool(api.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
            finally:
                api.CloseHandle(handle)
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False

    def test_ensure_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = ProcessManager(tmp)
            spec = ProcessSpec("idle", [sys.executable, "-c", "import time; time.sleep(5)"])
            first = manager.ensure(spec)
            second = manager.ensure(spec)
            self.assertEqual(first, second)
            manager.stop("idle", timeout=5)


class ServiceCatalogTests(unittest.TestCase):
    """注册表与看门狗合并，注册表优先。"""

    class _Registry:
        DEFAULTS = {"core": {"port": 8790}, "state": {"port": 8798}}

        def get_service(self, name):
            ports = {"core": 8790, "state": 8798}
            return {"port": ports[name], "baseURL": "http://127.0.0.1:%s/v1" % ports[name],
                    "timeoutSeconds": 120, "healthPath": "/health"}

    def test_merge_prefers_registry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config").mkdir()
            (root / "config" / "watchdog.json").write_text(
                '{"services": [{"name": "core", "port": 8790, "task": "SynLove-CoreService"},'
                ' {"name": "fleet", "url": "http://127.0.0.1:17864/health"}]}', encoding="utf-8")
            catalog = ServiceCatalog(root=root, registry=self._Registry())
            self.assertEqual(catalog.port("core"), 8790)
            self.assertEqual(catalog.get("core")["task"], "SynLove-CoreService")
            self.assertEqual(catalog.port("fleet"), 17864)
            self.assertEqual(catalog.health_url("fleet"), "http://127.0.0.1:17864/health")

    def test_unknown_service_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            catalog = ServiceCatalog(root=Path(tmp), registry=self._Registry())
            with self.assertRaises(KeyError):
                catalog.get("notExist")

    def test_configured_service_environment_and_failure_are_preserved(self):
        """无参数；真实配置新增模型、环境覆盖和错误都必须通过目录传递。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "ServiceConfig.json"
            path.write_text(json.dumps({"version": 1, "services": {"tts": {
                "baseURL": "https://example.invalid/v1", "management": "external",
                "model": "fixture"}}}), encoding="utf-8")
            catalog = ServiceCatalog(root=root, registry=ServiceCatalog(path))
            self.assertIn("tts", catalog.services())
            self.assertEqual(catalog.health_url("tts"), "https://example.invalid/v1/health")
            with patch.dict(os.environ, {"SYNLOVE_TTS_BASE_URL": "https://other.invalid/api"}):
                self.assertEqual(catalog.health_url("tts"), "https://other.invalid/api/health")
            self.assertEqual(catalog.health_url("tts"), "https://example.invalid/v1/health")
            with patch.dict(os.environ, {"SYNLOVE_TTS_MANAGEMENT": "invalid"}):
                with self.assertRaisesRegex(ValueError, "management"):
                    catalog.services()

    def test_watchdog_https_and_ipv6_addresses(self):
        """无参数；守护专用目标支持 HTTPS 隐式端口和 IPv6，配置内容可重复读取。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config").mkdir()
            (root / "config/watchdog.json").write_text(json.dumps({"services": [
                {"name": "remote", "url": "https://example.invalid/health"},
                {"name": "ipv6", "url": "http://[::1]:17864/health"}]}), encoding="utf-8")
            catalog = ServiceCatalog(root=root, registry=self._Registry())
            self.assertEqual(catalog.port("remote"), 443)
            self.assertEqual(catalog.port("ipv6"), 17864)
            entry = catalog.get("core")
            entry["port"] = 1
            self.assertEqual(catalog.port("core"), 8790)

    def test_catalog_keeps_lifecycle_configuration(self):
        """无参数；统一目录必须保留注册表提供的生命周期字段，供管理器直接消费。"""
        class Registry(self._Registry):
            def get_service(self, name):
                value = super().get_service(name)
                value.update({"management": "external", "dataDir": "runtime/state",
                              "apiKeyEnv": "SYNLOVE_STATE_API_KEY"})
                return value

        with tempfile.TemporaryDirectory() as tmp:
            catalog = ServiceCatalog(root=Path(tmp), registry=Registry())
            entry = catalog.get("state")
            self.assertEqual(entry["management"], "external")
            self.assertEqual(entry["dataDir"], "runtime/state")
            self.assertEqual(entry["apiKeyEnv"], "SYNLOVE_STATE_API_KEY")

    def test_watchdog_policy_projects_from_service_catalog(self):
        """服务目录内的 watchdog 策略应直接投影为守护目标。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "ServiceConfig.json"
            path.write_text(json.dumps({"version": 1, "services": {
                "state": {"baseURL": "http://127.0.0.1:8802/v1", "management": "external",
                          "watchdog": {"task": "fixture-state", "note": "Facts"}},
            }, "watchdog": {"intervalSeconds": 11, "failThreshold": 3}}), encoding="utf-8")
            catalog = ServiceCatalog(path, root=root)
            config = catalog.watchdog_config()
            self.assertEqual(config["intervalSeconds"], 11)
            self.assertEqual(catalog.watched_services()[0]["name"], "state")
            self.assertEqual(catalog.watched_services()[0]["task"], "")


class TerminalGatewayTests(unittest.TestCase):
    """指令出口统一封装超时与错误语义。"""

    class _Client:
        def __init__(self, reply=None, error=None):
            self.reply = reply or {"ok": True}
            self.error = error
            self.calls = []

        def execute_command(self, device, command, wait_seconds=None):
            self.calls.append((device, command, wait_seconds))
            if self.error:
                raise self.error
            return self.reply

    def test_dispatch_passes_kind_and_params(self):
        gateway = TerminalGateway(Path("."))
        client = self._Client({"ok": True, "stdout": "hi"})
        with patch.object(TerminalGateway, "client", return_value=client):
            reply = gateway.dispatch("phone", "shell.exec", {"command": "echo hi"})
        self.assertTrue(reply["ok"])
        self.assertEqual(client.calls[0][1], {"type": "shell.exec", "command": "echo hi"})

    def test_dispatch_wraps_error(self):
        gateway = TerminalGateway(Path("."))
        client = self._Client(error=OSError("refused"))
        with patch.object(TerminalGateway, "client", return_value=client):
            with self.assertRaises(RuntimeError) as context:
                gateway.dispatch("phone", "device.probe")
        self.assertIn("device=phone", str(context.exception))

    def test_dispatch_sends_pc_parameters_in_protocol_envelope(self):
        """无参数；文件操作以内部动作字典传递，不能覆盖协议外层类型。"""
        gateway = TerminalGateway(Path("."))
        client = self._Client()
        with patch.object(TerminalGateway, "client", return_value=client):
            gateway.dispatch("pc", "file", {"action": "stat", "path": "cache/demo"}, nested=True)
        self.assertEqual(client.calls[0][1], {"type": "file", "params": {"action": "stat", "path": "cache/demo"}})


if __name__ == "__main__":
    unittest.main()
