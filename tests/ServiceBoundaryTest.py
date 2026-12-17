"""微服务回归：真实 HTTP/CLI + 伪模型，不加载权重或发送消息。

参数：python -m unittest discover -s tests -p ServiceBoundaryTest.py -v。
随机端口、临时文件由测试持有，验证音频字节、鉴权和生命周期归属。
"""

import concurrent.futures
import contextlib
import importlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import wave
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "services")]
from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.ServiceClient import ServiceClient
from kernel.transport.BoundedHttpServer import BoundedHttpServer

MODEL_ROOT = Path(os.environ.get("SYNLOVE_MODEL_SERVICE_ROOT") or ROOT.parent / "backend-service").resolve()
TTS_SERVICE = MODEL_ROOT / "synlove-tts" / "services"
ASR_SERVICE = MODEL_ROOT / "synlove-asr" / "services"
sys.path[:0] = [str(TTS_SERVICE), str(ASR_SERVICE), str(MODEL_ROOT)]
_repo_fixture = tempfile.TemporaryDirectory()
(Path(_repo_fixture.name) / "models").mkdir()


def load_audio_service(name, path):
    """name 为隔离模块名，path 为 Models 仓源码；加载真实服务端协议供假模型验证。"""
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError("模型服务源码不可用：" + str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


whisper = load_audio_service("synlove_asr_service", ASR_SERVICE / "whisperService.py")
with patch.dict(os.environ, {"BREEZE_REPO": _repo_fixture.name}):
    breeze = load_audio_service("synlove_tts_service", TTS_SERVICE / "breezeTtsService.py")


@contextlib.contextmanager
def server_fixture(module, token="test-only-key"):
    """module 为真实音频模块；以假模型替代计算，返回客户端配置和调用记录。"""
    calls = []
    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / "result.wav"
        with wave.open(str(output), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(16000)
            handle.writeframes(b"\0" * 3200)

        def fake_transcribe(path, language, vad_filter=True):
            """读取服务端临时文件，记录实际收到的字节。"""
            calls.append((path, Path(path).read_bytes()))
            return {"ok": True, "text": "欣爱测试", "language": language, "segments": []}

        def fake_speak(*args, on_audio=None, **kwargs):
            """记录请求并返回有效 WAV，不调用模型；兼容流式 on_audio 回调。"""
            calls.append(args)
            if on_audio is not None:
                on_audio(b"\0" * 3200)
            return str(output), 0.1, 1

        name = "asr" if module is whisper else "tts"
        key_env = "SYNLOVE_" + name.upper() + "_API_KEY"
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {key_env: token}))
            stack.enter_context(patch.object(module, "transcribe" if module is whisper else "speak",
                                             fake_transcribe if module is whisper else fake_speak))
            residency = SimpleNamespace(request_slot=contextlib.nullcontext,
                                        coordinator=SimpleNamespace(idle_seconds=600))
            stack.enter_context(patch.object(module.Handler, "residency", residency, create=True))
            if module is breeze:
                diagnostics = SimpleNamespace(write_event=lambda *args, **kwargs: None,
                                              record_request=lambda *args, **kwargs: None)
                stack.enter_context(patch.dict(module._state, {"exit_after_request": False,
                                                                "diagnostics": diagnostics}))
                stack.enter_context(patch.object(module, "free_vram_mb", lambda: 0))
            server = BoundedHttpServer(("127.0.0.1", 0), module.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            # Windows 全量回归同时启动多个真实进程；本套件验证协议，不将调度抖动当作服务两秒延迟承诺。
            cfg = {"baseURL": f"http://127.0.0.1:{server.server_port}/v1", "timeoutSeconds": 10,
                   "model": "fake", "apiKeyEnv": key_env, "management": "external",
                   "dialect": "whisper" if name == "asr" else "breeze",
                   "format": "wav", "host": "127.0.0.1", "port": server.server_port}
            try:
                yield cfg, calls, output
            finally:
                server.shutdown()
                server.server_close()
                thread.join(3)


class ServiceBoundaryTest(unittest.TestCase):
    """验证真实音频 HTTP 入口、命令行和故障分支。"""

    @classmethod
    def setUpClass(cls):
        """无参数；创建隔离模型配置，默认测试不依赖生产目录或私人凭据。"""
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name)
        services = {
            name: {"baseURL": "http://127.0.0.1:%d/v1" % port, "model": "fixture",
                   "management": "external", "apiKeyRef": ""}
            for name, port in (("tts", 7862), ("asr", 8081), ("llm", 8080))
        }
        services["session"] = {"mode": "remote"}
        path = root / "serviceConfig.json"
        path.write_text(json.dumps({"version": 1, "services": services}), encoding="utf-8")
        for name in ("modelConfig.json", "secrets.json"):
            (root / name).write_text("{}", encoding="utf-8")
        env = patch.dict(os.environ, {"SYNLOVE_MODEL_CONFIG_DIR": str(root),
                                      "SYNLOVE_SERVICE_CONFIG": str(path), "PYTHONUTF8": "1"})
        env.start()
        cls.addClassCleanup(env.stop)
        if "start_stack" not in sys.modules:
            cls.addClassCleanup(sys.modules.pop, "start_stack", None)

    def test_tts_binary(self):
        """TTS 返回可解码 WAV，不返回服务端路径。"""
        with server_fixture(breeze) as (cfg, calls, _):
            audio, fmt = ServiceClient(cfg).synthesize("你好")
            self.assertEqual(fmt, "wav")
            with wave.open(io.BytesIO(audio)) as handle:
                self.assertEqual(handle.getnframes(), 1600)
            self.assertEqual(calls[0][0], "你好")

    def test_asr_upload_and_cleanup(self):
        """上传真实字节，转写后删除服务端临时文件。"""
        with server_fixture(whisper) as (cfg, calls, audio):
            result = ServiceClient(cfg).transcribe(audio, "zh")
            self.assertEqual(result["text"], "欣爱测试")
            self.assertEqual(calls[0][1], audio.read_bytes())
            self.assertNotEqual(Path(calls[0][0]), audio)
        self.assertFalse(Path(calls[0][0]).exists())

    def test_auth_denied(self):
        """错误密钥拒绝且不调用模型。"""
        with server_fixture(breeze) as (cfg, calls, _):
            cfg["apiKeyEnv"] = "TEST_WRONG_KEY"
            with patch.dict(os.environ, {"TEST_WRONG_KEY": "wrong"}):
                with self.assertRaisesRegex(RuntimeError, "401"):
                    ServiceClient(cfg).synthesize("你好")
            self.assertEqual(calls, [])

    def test_repeated_auth_denial_keeps_http_status_and_service_alive(self):
        """32次并发错误鉴权保持401，之后正常合成仍可用，不调用未授权模型。"""
        from concurrent.futures import ThreadPoolExecutor
        with server_fixture(breeze) as (cfg, calls, _):
            wrong = {**cfg, "apiKeyEnv": "TEST_WRONG_KEY"}
            def reject_request(_index):
                """索引仅用于并发计数；每个写请求只调用一次。"""
                with self.assertRaisesRegex(RuntimeError, "401"):
                    ServiceClient(wrong).synthesize("人工鉴权测试")
            with patch.dict(os.environ, {"TEST_WRONG_KEY": "wrong"}):
                with ThreadPoolExecutor(max_workers=8) as pool:
                    list(pool.map(reject_request, range(32)))
            self.assertEqual(calls, [])
            self.assertTrue(ServiceClient(cfg).synthesize("正常请求")[0])

    def test_response_size_limit(self):
        """完整响应超出调用方上限时明确失败。"""
        with server_fixture(breeze) as (cfg, _, _):
            with self.assertRaisesRegex(ValueError, "大小上限"):
                ServiceClient(cfg).request("/audio/speech", b'{"input":"test"}', "application/json", limit=16)

    def test_standard_tts_omits_native_options(self):
        """严格的远程供应商只收到标准字段，不能混入 Breeze 自定义参数。"""
        client = ServiceClient({"model": "remote", "format": "wav", "voice": "alloy"})
        with patch.object(client, "request", return_value=(b"audio", "audio/wav")) as request:
            client.synthesize("你好", instruction="甜美", cfgScale=4, seed=42)
            payload = json.loads(request.call_args[0][1])
            self.assertEqual(set(payload), {"model", "input", "voice", "response_format"})
            self.assertEqual(payload["voice"], "alloy")

    def test_registry_rejects_remote_managed(self):
        """远程地址不允许自动托管。"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ServiceConfig.json"
            path.write_text(json.dumps({"version": 1, "services": {"tts": {
                "baseURL": "https://example.invalid/v1", "management": "managed"}}}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "回环"):
                ServiceCatalog(path).get_service("tts")

    def test_registry_override_defaults_external(self):
        """单独覆盖地址时自动退出托管，并关闭本机显存门控。"""
        with patch.dict(os.environ, {"SYNLOVE_LLM_BASE_URL": "https://example.invalid/v1"}):
            registry = ServiceCatalog()
            cfg = registry.get_service("llm")
            self.assertEqual(cfg["management"], "external")
            env = {}
            registry.apply_environment(env)
            self.assertEqual(env["DSH_GEMMA_MIN_FREE_VRAM_MB"], "0")
            self.assertEqual(env["GEMMA_LOCAL_BASE_URL"], cfg["baseURL"])

    def test_session_service_environment_is_explicit(self):
        """session 模式、远程地址和超时必须进入 Harness 子进程环境，避免默认双写。"""
        registry = ServiceCatalog()
        env = {}
        registry.apply_environment(env)
        session = registry.get_service("session")
        self.assertEqual(env["SYNLOVE_SESSION_MODE"], session["mode"])
        self.assertEqual(env["SYNLOVE_SESSION_BASE_URL"], session["baseURL"])
        self.assertEqual(env["SYNLOVE_SESSION_TIMEOUT_MS"], str(int(session["timeoutSeconds"] * 1000)))

    def test_harness_provider_has_usable_no_auth_reference(self):
        """Models代理使用占位凭据，删除旧供应商环境且保留已登记模型身份。"""
        import start_stack
        cfg = {"providers": {"gemma-local": {"apiKeyEnv": "SYNLOVE_MODEL_PROXY_TEST",
            "baseURLEnv": "SYNLOVE_MODEL_PROXY_BASE_TEST", "baseURL": "http://127.0.0.1:8810/_model/gemma-local",
            "models": [{"id": "original"}, {"id": "second"}]}},
            "retiredEnvironmentRefs": ["OLD_PROVIDER_KEY", "OLD_PROVIDER_BASE"],
            "defaultModel": {"provider": "gemma-local", "model": "original"}}
        env = {"OLD_PROVIDER_KEY": "secret", "OLD_PROVIDER_BASE": "https://old.example",
               "SYNLOVE_MODEL_PROXY_TEST": "wrong-key", "SYNLOVE_MODEL_PROXY_BASE_TEST": "https://old.example"}
        start_stack.apply_model_environment(cfg, env)
        self.assertNotIn("OLD_PROVIDER_KEY", env)
        self.assertNotIn("OLD_PROVIDER_BASE", env)
        self.assertEqual(env["SYNLOVE_MODEL_PROXY_TEST"], "synlove-no-auth")
        self.assertEqual(env["SYNLOVE_MODEL_PROXY_BASE_TEST"], cfg["providers"]["gemma-local"]["baseURL"])
        self.assertEqual(start_stack.collect_secrets(cfg)["SYNLOVE_MODEL_PROXY_TEST"], "synlove-no-auth")
        self.assertEqual(len(cfg["providers"]["gemma-local"]["models"]), 2)

    def test_bad_format_and_json(self):
        """不支持的格式和无效 JSON 返回 400。"""
        with server_fixture(breeze) as (cfg, calls, _):
            with self.assertRaisesRegex(RuntimeError, "400"):
                ServiceClient(cfg).synthesize("你好", response_format="mp3")
            with self.assertRaisesRegex(RuntimeError, "400"):
                ServiceClient(cfg).request("/audio/speech", b"[1]", "application/json")
            self.assertEqual(calls, [])

    def test_asr_missing_upload(self):
        """跨机器入口拒绝文件路径 JSON。"""
        with server_fixture(whisper) as (cfg, calls, _):
            with self.assertRaisesRegex(RuntimeError, "400"):
                ServiceClient(cfg).request("/audio/transcriptions", b'{"path":"x"}', "application/json")
            self.assertEqual(calls, [])

    def test_asr_wrong_content_type_keeps_400_and_recovers(self):
        """无参数；大小中文JSON均明确400，未调用模型，之后合法音频仍可正常转写。"""
        with server_fixture(whisper) as (cfg, calls, audio):
            for count in (1, 10000, 100000):
                body = json.dumps({'path': '欣' * count}, ensure_ascii=False).encode('utf-8')
                for _ in range(8):
                    with self.assertRaisesRegex(RuntimeError, '400'):
                        ServiceClient(cfg).request('/audio/transcriptions', body, 'application/json')
            self.assertEqual(calls, [])
            self.assertEqual(ServiceClient(cfg).transcribe(audio, 'zh')['text'], '欣爱测试')

    def test_concurrent_requests_are_bounded(self):
        """压力中允许繁忙拒绝，成功响应完整，服务压力后仍可用。"""
        with server_fixture(breeze) as (cfg, _, _):
            def run(index):
                """index 区分并发请求；记录成功或明确的繁忙状态。"""
                try:
                    audio, _ = ServiceClient(cfg).synthesize("测试" + str(index))
                    self.assertTrue(audio.startswith(b"RIFF"))
                    return "ok"
                except RuntimeError as error:
                    self.assertIn("429", str(error))
                    return "busy"
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(run, range(32)))
            self.assertEqual(len(results), 32)
            self.assertIn("ok", results)
            self.assertTrue(ServiceClient(cfg).synthesize("结束")[0].startswith(b"RIFF"))

    def test_busy_json_and_upload_keep_429_without_model_calls(self):
        """无参数；持有各模型槽，中文JSON与音频上传均稳定返回429，解锁后仍能正常服务。"""
        for module in (breeze, whisper):
            with server_fixture(module) as (cfg, calls, audio):
                lock = breeze.Handler.request_lock if module is breeze else whisper._request_lock
                lock.acquire()
                try:
                    for _ in range(16):
                        with self.assertRaisesRegex(RuntimeError, '429'):
                            if module is breeze:
                                ServiceClient(cfg).synthesize('欣爱' * 10000)
                            else:
                                ServiceClient(cfg).transcribe(audio, 'zh')
                    self.assertEqual(calls, [])
                finally:
                    lock.release()
                if module is breeze:
                    self.assertTrue(ServiceClient(cfg).synthesize('恢复')[0].startswith(b'RIFF'))
                else:
                    self.assertEqual(ServiceClient(cfg).transcribe(audio, 'zh')['text'], '欣爱测试')

    def test_cli_asr(self):
        """真实 CLI 读取配置并上传音频，不启动本机模型。"""
        with server_fixture(whisper) as (cfg, _, audio):
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "ServiceConfig.json"
                path.write_text(json.dumps({"version": 1, "services": {"asr": cfg}}), encoding="utf-8")
                env = {**os.environ, "SYNLOVE_SERVICE_CONFIG": str(path), "PYTHONUTF8": "1"}
                result = subprocess.run([sys.executable, str(ROOT / "tools" / "transcribe.py"), str(audio)],
                                        env=env, capture_output=True, text=True, encoding="utf-8", timeout=10)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("欣爱测试", result.stdout)

    def test_cli_tts(self):
        """真实 CLI 将远程字节保存为调用机文件。"""
        with server_fixture(breeze) as (cfg, _, audio):
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "ServiceConfig.json"
                path.write_text(json.dumps({"version": 1, "services": {"tts": cfg}}), encoding="utf-8")
                env = {**os.environ, "SYNLOVE_SERVICE_CONFIG": str(path), "PYTHONUTF8": "1"}
                result = subprocess.run([sys.executable, str(ROOT / "tools" / "speak.py"), "你好"],
                                        env=env, capture_output=True, text=True, encoding="utf-8", timeout=10)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                target = Path(result.stdout.strip().splitlines()[-1])
                safe = target.is_relative_to(ROOT / "runtime" / "tts") and target.suffix == ".wav"
                self.assertTrue(safe)
                try:
                    self.assertEqual(target.read_bytes(), audio.read_bytes())
                finally:
                    if safe:
                        target.unlink(missing_ok=True)

    def test_launcher_external_never_requests_modelhub(self):
        """外部 LLM 由部署平台管理，启动器不请求加载模型。"""
        import start_stack
        with patch.dict(os.environ, {"SYNLOVE_LLM_BASE_URL": "https://example.invalid/v1"}):
            with patch.object(start_stack, "ModelHubGateway") as gateway:
                env = {}
                self.assertEqual(start_stack.ensure_gemma_server(env), "external")
                gateway.assert_not_called()

    def test_launcher_managed_loads_registered_gemma(self):
        """托管 LLM 通过 ModelHub 加载登记模型，失败时保留具体错误。"""
        import start_stack
        catalog = Mock()
        catalog.get_service.side_effect = lambda name: (
            {"management": "managed"} if name == "llm" else
            {"baseURL": "http://127.0.0.1:8810"})
        gateway = Mock()
        gateway.load.return_value = {"ok": True, "model": "llm-gemma"}
        with patch.object(start_stack, "service_catalog", return_value=catalog), \
                patch.object(start_stack, "ModelHubGateway", return_value=gateway):
            self.assertEqual(start_stack.ensure_gemma_server({}), "modelhub_ready")
            gateway.load.assert_called_once_with("llm-gemma")
            gateway.load.return_value = {"ok": False, "error": "模型启动超时"}
            with self.assertRaisesRegex(RuntimeError, "模型启动超时"):
                start_stack.ensure_gemma_server({})

    def test_guard_does_not_restart_for_external(self):
        """外部服务由部署平台管理，本机巡检不重启整个系统。"""
        sys.path.insert(0, str(ROOT / "tools"))
        guard = importlib.import_module("guardService")
        with patch.dict(os.environ, {"SYNLOVE_LLM_BASE_URL": "https://example.invalid/v1"}):
            with patch.object(guard, "restart_stack") as restart:
                guard.check_semantic_health({})
                self.assertIsNone(guard._health["gemma_ok"])
                restart.assert_not_called()

    def test_video_uses_upload_and_never_unloads_external(self):
        """视频 ASR 也上传字节，external 模式不发送卸载请求。"""
        from pluginService.plugins.video.steps.SpeechRecognizer import SpeechRecognizer
        with server_fixture(whisper) as (cfg, calls, audio):
            with patch.object(ServiceCatalog, "get_service", return_value=cfg):
                recognizer = SpeechRecognizer({})
                result = recognizer.transcribe(audio)
                self.assertEqual(result["text"], "欣爱测试")
                self.assertEqual(calls[0][1], audio.read_bytes())
                self.assertFalse(hasattr(recognizer, "unload"))

    def test_video_large_wav_chunks(self):
        """长音频分块上传并还原每块的时间偏移。"""
        import pluginService.plugins.video.steps.SpeechRecognizer as steps
        with server_fixture(whisper) as (cfg, calls, _):
            original = whisper.transcribe

            def transcribe_segments(*args):
                """给假转写补时间戳，验证分块聚合不会重置时间线。"""
                result = original(*args)
                result["segments"] = [{"start": 0, "end": 0.01, "text": "测试"}]
                return result

            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "long.wav"
                with wave.open(str(path), "wb") as audio:
                    audio.setnchannels(1)
                    audio.setsampwidth(2)
                    audio.setframerate(16000)
                    audio.writeframes(b"\0" * 16000)
                with patch.object(ServiceCatalog, "get_service", return_value=cfg), \
                        patch.object(steps, "MAX_AUDIO", 8192), patch.object(whisper, "transcribe", transcribe_segments):
                    recognizer = steps.SpeechRecognizer({})
                    result = recognizer.transcribe(path)
                self.assertEqual(len(calls), 4)
                self.assertEqual(result["text"], "欣爱测试" * 4)
                self.assertTrue(all(len(raw) < 8192 for _, raw in calls))
                self.assertEqual([part["start"] for part in result["segments"]], [0, 0.128, 0.256, 0.384])


if __name__ == "__main__":
    unittest.main()
