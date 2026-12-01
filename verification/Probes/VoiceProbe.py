"""语音能力探测：TTS 合成与 ASR 识别。

功能：标准模式只看两个语音服务是否就绪；深度模式跑一次 TTS→ASR 往返，验证真实可听可识。
注册参数：root 为仓库根，http 为 HttpProbe，settings 为配置；deep 控制是否跑往返。
默认参数：deep 为 False。
"""

import io
import os
import sys
import urllib.error
import tempfile
import time

from verification.ProbeResult import ProbeResult


class VoiceProbe:
    """语音合成与识别。"""

    def __init__(self, root, http, settings, deep=False):
        """root 为仓库根；http 为 HttpProbe；settings 预留；deep 控制是否做往返。"""
        self.root = root
        self.http = http
        self.settings = settings
        self.deep = deep
        self._env_loaded = False

    def run(self):
        """无参数；返回语音类 ProbeResult 列表。"""
        self._load_env()
        results = [self._services()]
        if self.deep:
            results.append(self._roundtrip())
        else:
            results.append(ProbeResult("voice-roundtrip", "语音合成→识别往返", True,
                                       "默认模式跳过（加 --deep 跑真实往返）", skipped=True,
                                       category="语音"))
        return results

    def _load_env(self):
        """无参数；把运维 env 里的密钥补进进程环境，避免复制一份凭据。"""
        if self._env_loaded:
            return
        path = os.path.join(os.path.dirname(os.path.dirname(self.root)), "ops", "synlove-server.env")
        if os.path.isfile(path):
            for line in io.open(path, encoding="utf-8", errors="replace").read().splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, value = line.split("=", 1)
                    os.environ.setdefault(key.strip(), value.strip())
        self._env_loaded = True

    def _clients(self):
        """无参数；返回 (tts 客户端, asr 客户端)；配置统一来自 serviceConfig.json。"""
        sys.path.insert(0, self.root)
        from services.ServiceClient import ServiceClient
        from kernel.registry.ServiceCatalog import ServiceCatalog
        registry = ServiceCatalog(os.path.join(self.root, "config", "serviceConfig.json"))
        return ServiceClient(registry.get_service("tts")), ServiceClient(registry.get_service("asr"))

    def _services(self):
        """无参数；检查 TTS/ASR 服务根接口可达且鉴权通过（HTTP 层，不经过 /v1 前缀）。"""
        import urllib.request
        sys.path.insert(0, self.root)
        from services.ServiceCredential import ServiceCredential
        from kernel.registry.ServiceCatalog import ServiceCatalog
        registry = ServiceCatalog(os.path.join(self.root, "config", "serviceConfig.json"))
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        rows = {}
        statuses = {}
        for name, path in (("tts", "/health"), ("asr", "/v1/models")):
            cfg = registry.get_service(name)
            origin = str(cfg.get("baseURL") or "").split("/v1")[0]
            key = ServiceCredential.resolve_key(cfg)
            request = urllib.request.Request(origin + path,
                                             headers={"Authorization": "Bearer " + key} if key else {})
            try:
                with opener.open(request, timeout=10) as response:
                    statuses[name] = response.status
                    rows[name] = "HTTP %d" % response.status
            except urllib.error.HTTPError as error:
                statuses[name] = error.code
                rows[name] = "HTTP %d" % error.code
            except Exception as error:  # noqa: BLE001
                statuses[name] = 0
                rows[name] = "%s: %s" % (type(error).__name__, str(error)[:60])
        # 200 表示就绪；404 说明服务在跑但没有该只读路由；5xx/连不上才算失败。
        ok = statuses.get("tts") == 200 and statuses.get("asr") in (200, 404)
        detail = "；".join("%s=%s" % (key, value) for key, value in rows.items())
        return ProbeResult("voice-services", "语音服务就绪", ok, detail, rows, category="语音")

    def _roundtrip(self):
        """无参数；合成一句中文再识别回来，确认语音链路可用。"""
        tts_client, asr_client = self._clients()
        text = "欣爱语音自检，今天也要顺利。"
        try:
            started = time.time()
            audio, fmt = tts_client.synthesize(text)
            tts_seconds = round(time.time() - started, 1)
            path = os.path.join(tempfile.gettempdir(), "verify-voice-roundtrip.wav")
            open(path, "wb").write(audio)
            started = time.time()
            result = asr_client.transcribe(path, language="zh")
            asr_seconds = round(time.time() - started, 1)
        except Exception as error:  # noqa: BLE001
            return ProbeResult("voice-roundtrip", "语音合成→识别往返", False,
                               "%s: %s" % (type(error).__name__, str(error)[:160]), category="语音")
        heard = str((result or {}).get("text") or "").strip()
        ok = len(audio) > 2000 and len(heard) >= 2
        detail = "合成 %d 字节/%.1fs；识别「%s」/%.1fs" % (len(audio), tts_seconds, heard, asr_seconds)
        return ProbeResult("voice-roundtrip", "语音合成→识别往返", ok, detail,
                           {"bytes": len(audio), "text": heard, "asr_seconds": asr_seconds},
                           category="语音")
