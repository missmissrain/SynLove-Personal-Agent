"""统一启动回归。使用临时停止标记和启动函数桩，不连接真实模型、QQ或微信，不改变生产文件。"""

import json
import os
import shutil
from contextlib import ExitStack
import tempfile
import unittest
import sys
import atexit
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, call

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_catalog_dir = Path(tempfile.mkdtemp(prefix="synlove-startup-catalog-"))
(_catalog_dir / "modelConfig.json").write_text("{}", encoding="utf-8")
(_catalog_dir / "serviceConfig.json").write_text(
    '{"version":1,"services":{"core":{"webURL":"http://127.0.0.1:1"},'
    '"channels":{"weixinAdminURL":"http://127.0.0.1:2"},'
    '"llm":{"baseURL":"http://127.0.0.1:3/v1","management":"external","model":"fixture","timeoutSeconds":30}}}', encoding="utf-8")
os.environ.setdefault("SYNLOVE_MODEL_CONFIG_DIR", str(_catalog_dir))
os.environ.setdefault("GEMMA_SERVER_PORT", "3")
atexit.register(shutil.rmtree, _catalog_dir, True)
import start_stack
from services.StartupState import StartupState


class StartupFlowTests(unittest.TestCase):
    """验证暂停消费、取消竞态与云端启动不等待可选服务。"""

    def test_model_bootstrap_reads_models_gateway(self):
        """无参数；启动器仅向Models查询，Channels失联不影响Core元数据装配。"""
        catalog = SimpleNamespace(get_service=lambda name: {
            "baseURL": "http://127.0.0.1:8810"})
        config = {"providers": {"qwen": {"models": [{"id": "alpha"}]}},
                  "defaultModel": {"provider": "qwen", "model": "alpha"}}
        with patch.object(start_stack, "service_catalog", return_value=catalog), \
                patch.object(start_stack, "ModelHubGateway") as gateway:
            gateway.return_value.harness_bootstrap.return_value = config
            self.assertEqual(start_stack.load_model_config(), config)
            gateway.return_value.harness_bootstrap.assert_called_once_with()

    def test_core_model_policy_rejects_volcengine(self):
        """Models 返回火山默认模型时，Core 启动必须显式失败，避免误用火山 LLM。"""
        catalog = SimpleNamespace(get_service=lambda name: {"baseURL": "http://127.0.0.1:8810"})
        config = {"providers": {"volcengine": {"models": [{"id": "doubao"}]}},
                  "defaultModel": {"provider": "volcengine", "model": "doubao"}}
        with patch.object(start_stack, "service_catalog", return_value=catalog), \
                patch.object(start_stack, "ModelHubGateway") as gateway:
            gateway.return_value.harness_bootstrap.return_value = config
            with self.assertRaisesRegex(ValueError, "Core 仅允许 qwen"):
                start_stack.load_model_config()

    def test_core_model_policy_accepts_non_volcengine_failover(self):
        """Models 返回千问默认模型和非火山兼容故障转移链时，Core 启动配置正常通过。"""
        catalog = SimpleNamespace(get_service=lambda name: {"baseURL": "http://127.0.0.1:8810"})
        config = {"providers": {"qwen": {"models": [{"id": "qwen3.8-flash"}]}},
                  "defaultModel": {"provider": "qwen", "model": "qwen3.8-flash"},
                  "failover": {"order": [{"provider": "workbuddy", "model": "workbuddy"},
                                           {"provider": "qwen", "model": "qwen3.7-plus"}]}}
        with patch.object(start_stack, "service_catalog", return_value=catalog), \
                patch.object(start_stack, "ModelHubGateway") as gateway:
            gateway.return_value.harness_bootstrap.return_value = config
            self.assertIs(start_stack.load_model_config(), config)

    def test_core_model_policy_rejects_volcengine_failover(self):
        """即使默认是千问，Core 故障转移链也不得包含火山模型。"""
        catalog = SimpleNamespace(get_service=lambda name: {"baseURL": "http://127.0.0.1:8810"})
        config = {"providers": {"qwen": {"models": [{"id": "qwen3.8-flash"}]}},
                  "defaultModel": {"provider": "qwen", "model": "qwen3.8-flash"},
                  "failover": {"order": [{"provider": "volcengine", "model": "doubao"}]}}
        with patch.object(start_stack, "service_catalog", return_value=catalog), \
                patch.object(start_stack, "ModelHubGateway") as gateway:
            gateway.return_value.harness_bootstrap.return_value = config
            with self.assertRaisesRegex(ValueError, "禁止火山"):
                start_stack.load_model_config()

    def test_model_credentials_retire_legacy_refs_without_touching_other_owners(self):
        """旧模型引用从 Core 移除，代理仅保留占位值，无关记录及全局环境不变。"""
        import yaml
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".credentials.yaml"
            path.write_text(yaml.safe_dump({"refs": {"LEGACY_KEY": "fixture-old", "OTHER_KEY": "keep"},
                                            "records": [{"id": "unrelated"}]}), encoding="utf-8")
            config = {"providers": {"fixture": {"apiKeyEnv": "SYNLOVE_MODEL_PROXY_TEST",
                       "apiKey": "must-not-copy"}}, "retiredCredentialRefs": ["LEGACY_KEY"],
                       "tts": {"httpApiKeyEnv": "TTS_KEY", "httpApiKey": "must-not-copy"}}
            with patch.object(start_stack, "CREDENTIALS_FILE", path):
                start_stack.sync_credentials(config)
            value = yaml.safe_load(path.read_text(encoding="utf-8"))
            self.assertEqual(value["refs"], {"OTHER_KEY": "keep", "SYNLOVE_MODEL_PROXY_TEST": "synlove-no-auth"})
            self.assertEqual(value["records"], [{"id": "unrelated"}])
            self.assertEqual(len(list(Path(folder).glob(".credentials.yaml.bak-*"))), 1)

    @staticmethod
    def _model_env():
        """无参数；提供 Models 已登记模型的隔离启动标识。"""
        return {"DSH_DEFAULT_PROVIDER": "fixture-provider", "DSH_DEFAULT_MODEL": "fixture-model"}

    def test_harness_preserves_disabled_channel_probe(self):
        """无参数；启动器关闭探针后 Harness 不得重新写入默认路径。"""
        from coreService.HarnessRuntime import HarnessRuntime
        with tempfile.TemporaryDirectory() as folder:
            runtime = HarnessRuntime(Path(folder), 3081, web_port=31980)
            self.assertNotIn("DSH_WEIXIN_PROBE_LOG", runtime._child_env(self._model_env()))
            path = str(Path(folder) / "custom-probe.log")
            self.assertEqual(runtime._child_env({**self._model_env(), "DSH_WEIXIN_PROBE_LOG": path})[
                "DSH_WEIXIN_PROBE_LOG"], path)

    def test_harness_rejects_missing_model_identity(self):
        """Models 未提供默认模型时，Core 不注入静态模型副本。"""
        from coreService.HarnessRuntime import HarnessRuntime
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "Models 服务"):
                HarnessRuntime(Path(folder), 3081, web_port=31980)._child_env({})

    def test_startup_reads_qq_credentials_without_shared_secrets_file(self):
        """独立 QQ 凭据可从正常启动的合并入口读取。"""
        from channels.QqCredentials import QqCredentials
        from channels.ChannelBootstrap import ChannelBootstrap

        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"SYNLOVE_MODEL_CONFIG_DIR": folder}):
            root = Path(folder)
            store = QqCredentials(root)
            store.save({"appId": "fixture-id", "clientSecret": "fixture-secret"})
            self.assertEqual(ChannelBootstrap(root).snapshot()["qq"]["appId"], store.read()["appId"])
            self.assertEqual(ChannelBootstrap(root).snapshot()["qq"]["clientSecret"], "synlove-channel-proxy")
            (root / "secrets.json").write_text("{", encoding="utf-8")
            self.assertEqual(ChannelBootstrap(root).snapshot()["qq"]["appId"], store.read()["appId"])
            self.assertEqual(ChannelBootstrap(root).snapshot()["qq"]["clientSecret"], "synlove-channel-proxy")

    def test_startup_ignores_invalid_legacy_qq_after_migration(self):
        """历史共享配置损坏时只读取已迁入的 Channels 私有 QQ 凭据。"""
        from channels.ChannelBootstrap import ChannelBootstrap
        from channels.QqCredentials import QqCredentials
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            deployment = root / "secrets.json"
            deployment.write_text('{"qq": ["invalid"]}', encoding="utf-8")
            legacy = root / "config" / "secrets.json"
            legacy.parent.mkdir()
            legacy.write_text('{"qq": {"appId": 123, "clientSecret": "fixture", "other": true}}', encoding="utf-8")
            QqCredentials(root).save({"appId": "123", "clientSecret": "fixture"})
            with patch.dict("os.environ", {"SYNLOVE_MODEL_CONFIG_DIR": folder}):
                self.assertEqual(ChannelBootstrap(root).snapshot()["qq"]["appId"], "123")
                self.assertEqual(ChannelBootstrap(root).snapshot()["qq"]["clientSecret"], "synlove-channel-proxy")

    def test_channel_bootstrap_reads_weixin_without_models_gateway(self):
        """微信启动字段和 token 由 Channels 仓储提供，不进入 Models 返回值。"""
        from channels.ChannelBootstrap import ChannelBootstrap
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {
                "SYNLOVE_MODEL_CONFIG_DIR": folder}):
            root = Path(folder)
            from channels.WeixinCredentials import WeixinCredentials
            store = WeixinCredentials(root)
            store.config_path.parent.mkdir(parents=True)
            store.config_path.write_text(json.dumps({"weixin": {
                "baseURLEnv": "WEIXIN_BASE_URL", "tokenEnv": "WEIXIN_TOKEN"}}), encoding="utf-8")
            store.secret_path.write_text(json.dumps({"weixin": {
                "token": "fixture-token"}}), encoding="utf-8")
            value = ChannelBootstrap(root).snapshot()
            import hashlib
            self.assertEqual(value["weixin"]["token"], hashlib.sha256(b"fixture-token").hexdigest())
            self.assertIn("WEIXIN_TOKEN", value["retiredCredentialRefs"])
            self.assertEqual(value["weixin"]["tokenEnv"], "WEIXIN_ILINK_BOT_TOKEN")

    def test_old_stop_is_consumed_only_on_success(self):
        """旧暂停由Facts在显式确认启动成功后清理，Core不读取标记文件。"""
        from facts.StackGuardian import StackGuardian
        with tempfile.TemporaryDirectory() as folder:
            guardian = StackGuardian(folder)
            guardian.pause("old", 60000)
            state = StartupState(folder, client=SimpleNamespace(startup_state=guardian.startup_state))
            self.assertFalse(state.was_stopped())
            self.assertTrue(guardian.snapshot()["paused"])
            self.assertTrue(state.complete_start())
            self.assertFalse(guardian.snapshot()["paused"])

    def test_new_stop_cannot_be_cleared_by_old_start(self):
        """新的停止覆盖旧版本时，Facts拒绝旧启动器的完成请求。"""
        from facts.StackGuardian import StackGuardian
        with tempfile.TemporaryDirectory() as folder:
            guardian = StackGuardian(folder)
            guardian.pause("old", 60000)
            state = StartupState(folder, client=SimpleNamespace(startup_state=guardian.startup_state))
            guardian.pause("new", 60000)
            self.assertTrue(state.was_stopped())
            self.assertFalse(state.complete_start())
            self.assertEqual(guardian.snapshot()["paused_reason"], "new")

    def test_new_stop_is_detected_without_previous_marker(self):
        """首次启动途中收到停止，同样保留新暂停；Facts不可用不采用本地替身。"""
        from facts.StackGuardian import StackGuardian
        with tempfile.TemporaryDirectory() as folder:
            guardian = StackGuardian(folder)
            state = StartupState(folder, client=SimpleNamespace(startup_state=guardian.startup_state))
            guardian.pause("stop", 60000)
            self.assertTrue(state.was_stopped())
            self.assertFalse(state.complete_start())
            def unavailable(*args):
                """args为启动查询参数；模拟Facts不可达。"""
                raise RuntimeError("Facts unavailable")
            with self.assertRaises(RuntimeError):
                StartupState(folder, client=SimpleNamespace(startup_state=unavailable))

    def test_portable_registration_and_startup_arguments(self):
        """实际启动器加载附加 patch，且使用当前生产路径，不改用户 profile。"""
        from coreService.HarnessRuntime import HarnessRuntime
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "config").mkdir()
            terminal = root / "terminalComponent"
            entry = root / "terminalService/tools/TerminalMcp.py"
            entry.parent.mkdir(parents=True)
            entry.write_text("# isolated entry", encoding="utf-8")
            bridge = root / "config/terminalConnection.json"
            bridge.write_text(json.dumps({"repositoryRoot": str(terminal),
                                          "adminURL": "http://127.0.0.1:17864",
                                          "adminToken": "fixture"}), encoding="utf-8")
            from unittest.mock import Mock
            profile = root / "config/weixinDoubaoProfile.patch.yml"
            old = ("- insert:\r\n"
                   "    - id: mcp-reminders\r\n"
                   "      config:\r\n"
                   "        args: ['G:/legacy/reminders/mcp/reminderMcp.py'] # reminder\r\n"
                   "    - id: mcp-video\r\n"
                   "      config:\r\n"
                   "        args:\r\n"
                   "          - G:/legacy/videoDigest/mcp/videoMcp.py # video\r\n"
                   "        personaSuffix: !!js process.env.FIXTURE\r\n"
                   "- id: custom\r\n"
                   "  config:\r\n"
                   "    prompt: |-\r\n"
                   "      args: ['G:/legacy/reminders/mcp/reminderMcp.py']\r\n").encode("utf-8")
            profile.write_bytes(old)
            manager = Mock()
            HarnessRuntime(root, 3081, manager=manager, web_port=31980).start(self._model_env())
            spec = manager.spawn.call_args.args[0]
            bridge_script = json.dumps((root / "pluginService/service/PluginMcpBridge.py").as_posix())
            expected = old.replace(
                b"['G:/legacy/reminders/mcp/reminderMcp.py'] # reminder",
                f'[{bridge_script}, "reminders"] # reminder'.encode(),
            ).replace(
                b"G:/legacy/videoDigest/mcp/videoMcp.py # video\r\n",
                f'{bridge_script} # video\r\n          - "video"\r\n'.encode(),
            )
            self.assertEqual(profile.read_bytes(), expected)
            HarnessRuntime(root, 3081, manager=manager, web_port=31980).start(self._model_env())
            self.assertEqual(profile.read_bytes(), expected)
            self.assertEqual(Path(spec.cwd), root / "backend")
            self.assertEqual(spec.env["DSH_WEIXIN_INJECT_PORT"], "3081")
            command = spec.command
            self.assertEqual(command[command.index('--port') + 1], '31980')
            paths = [command[index + 1] for index, value in enumerate(command) if value == "--patch"]
            self.assertEqual(len(paths), 4)
            core = json.loads(Path(paths[-1]).read_text(encoding="utf-8"))
            self.assertEqual(core[-1]["insert"][0]["id"], "synlove-core-conversation")
            data = json.loads(Path(paths[-2]).read_text(encoding="utf-8"))
            cfg = data[0]["insert"][0]["config"]
            self.assertEqual(cfg["serverName"], "remote-cmd")
            self.assertEqual(cfg["args"], [str(entry), "--config", str(bridge)])
            self.assertTrue(cfg["toolCallTimeoutMs"] >= 210000)

    def test_readiness_stops_when_child_exits(self):
        """启动的真实子进程退出后，等待器应立即失败并保留退出码。"""
        from kernel.process.ProcessLaunch import spawn_hidden
        child = spawn_hidden([sys.executable, "-c", "raise SystemExit(23)"])
        self.assertEqual(child.wait(timeout=5), 23)
        with patch.object(start_stack, "port_open") as probe:
            self.assertFalse(start_stack.wait_harness_ready(child, 1))
            probe.assert_not_called()

    def test_harness_runtime_reaps_started_node(self):
        """用实际 Node 监听临时端口，验证共享进程管理器可回收该子进程。"""
        import shutil
        from coreService.HarnessRuntime import HarnessRuntime
        node = shutil.which("node")
        if not node:
            self.skipTest("需要 Node")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            entry = root / "backend/apps/cli/lib/bin.js"
            entry.parent.mkdir(parents=True)
            entry.write_text("require('node:net').createServer().listen(0, '127.0.0.1', "
                             "function () { console.log(this.address().port) })", encoding="utf-8")
            runtime = HarnessRuntime(root, 0, web_port=0)
            with patch.dict("os.environ", {"CONSOLE_NODE": node}), \
                 patch("coreService.HarnessRuntime.TerminalToolRegistration") as registration:
                registration.return_value.build_patch.return_value = root / "fixture.json"
                child = runtime.start({**os.environ, **self._model_env()})
            try:
                import time
                deadline = time.monotonic() + 5
                log = root / "runtime/harness-run.log"
                while not log.read_text().strip() and child.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.025)
                self.assertTrue(start_stack.port_open(int(log.read_text().strip())))
            finally:
                self.assertTrue(runtime.stop())
                self.assertIsNotNone(child.poll())

    def test_cloud_start_prioritizes_harness(self):
        """无参数；云端默认模型直接启动Harness，所有可选依赖只能在核心就绪后派生。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            registry = SimpleNamespace(
                get_service=lambda name: {
                    "management": "managed", "provider": "gemma-local",
                    **({"webURL": "http://127.0.0.1:19980"} if name == "core" else {}),
                    **({"weixinAdminURL": "http://127.0.0.1:19981"} if name == "channels" else {}),
                },
                apply_environment=lambda env: None)
            order = []
            def spawn_core(env):
                """env为假环境；记录核心派生而不启动进程。"""
                order.append("core")
                return SimpleNamespace(pid=1)
            def ready(*args):
                """args为就绪参数；记录核心确认顺序。"""
                order.append("ready")
                return True
            with ExitStack() as stack:
                stack.enter_context(patch.object(start_stack, "PROJECT_ROOT", root))
                startup = stack.enter_context(patch.object(start_stack, "StartupState"))
                startup.return_value.was_stopped.return_value = False
                startup.return_value.complete_start.return_value = True
                for name, value in (("ServiceCatalog", registry), ("core_ready", False),
                                    ("load_model_config", {"defaultModel": {"provider": "cloud"}}),
                                    ("load_console_env", []), ("sync_credentials", (0, []))):
                    stack.enter_context(patch.object(start_stack, name, return_value=value))
                model_service = stack.enter_context(patch(
                    "microServices.ServiceManager.ServiceManager.ensure_service"))
                calls = {}
                for name in ("kill_orphan_harness", "recover_weixin_startup",
                             "verify_harness_source", "apply_environment", "remember_python_for_console",
                             "sync_settings", "ensure_gemma_server", "ensure_opencode_server"):
                    calls[name] = stack.enter_context(patch.object(start_stack, name))
                stack.enter_context(patch.object(start_stack.HarnessRuntime, "start", side_effect=spawn_core))
                stack.enter_context(patch.object(start_stack, "wait_harness_ready", side_effect=ready))
                stack.enter_context(patch.object(start_stack.StartupServices, "detach_start",
                                                side_effect=lambda env: order.append("optional") or 2))
                self.assertEqual(start_stack.main(), 0)
                self.assertEqual(order, ["core", "ready", "optional"])
                self.assertEqual(model_service.call_args_list, [call("facts"), call("modelhub")])
                order.clear()
                with patch.object(sys, "argv", ["start_stack.py", "--core-only"]):
                    self.assertEqual(start_stack.main(), 0)
                self.assertEqual(order, ["core", "ready"])
                for name in ("ensure_gemma_server", "ensure_opencode_server"):
                    calls[name].assert_not_called()


if __name__ == "__main__":
    unittest.main()
