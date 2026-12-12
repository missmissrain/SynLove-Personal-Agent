"""功能：经统一 ModelHub 查询语音状态，深度模式执行合成识别往返。
实现：不读运维环境文件、不探测子模型端口；临时音频独占创建并清理。
注册参数：root 为项目根，http/settings 保留装配契约，deep 默认 False。
"""
import tempfile
import time
from pathlib import Path

from kernel.registry.ServiceCatalog import ServiceCatalog
from services.ModelHub import ModelHub
from verification.ProbeResult import ProbeResult
from verification.ProbeRunner import ProbeRunner


class VoiceProbe:
    """模型服务所属的语音状态和深度往返检查。"""

    def __init__(self, root, http, settings, deep=False):
        """root 为服务目录根；http/settings 为兼容参数；deep 允许加载模型和生成临时音频。"""
        self.root = root
        self.deep = deep

    def run(self, only=""):
        """only 为领域或案例筛选；不执行未选择案例。"""
        return ProbeRunner.run([
            ("voice-services", "语音", self._services),
            ("voice-roundtrip", "语音", self._roundtrip_case),
        ], only)

    def _hub(self):
        """无参数；返回模型统一门面，配置错误直接传播。"""
        return ModelHub(registry=ServiceCatalog(root=self.root))

    def _services(self):
        """无参数；只读模型服务状态，在线与权重驻留分别记录，不触发加载。"""
        manager = self._hub().manager()
        health = manager.health()
        state = manager.status()
        rows = {}
        for name in ("tts", "asr"):
            models = [item for item in state.get("models", [])
                      if item.get("service") == name and item.get("enabled", True)]
            rows[name] = {"registered": len(models),
                          "online": any(item.get("serviceOnline") is True for item in models),
                          "loaded": any(item.get("loaded") is True for item in models)}
        ok = (health.get("ok") is True and health.get("service") == "modelhub"
              and state.get("ok") is True and all(row["online"] for row in rows.values()))
        return ProbeResult("voice-services", "语音服务就绪", ok,
                           "；".join("%s 在线=%s 驻留=%s" % (name, row["online"], row["loaded"])
                                     for name, row in rows.items()), rows, category="语音")

    def _roundtrip_case(self):
        """无参数；标准模式跳过有模型加载副作用的往返。"""
        if self.deep:
            return self._roundtrip()
        return ProbeResult("voice-roundtrip", "语音合成→识别往返", False,
                           "需 --deep 才加载模型并生成音频", skipped=True, category="语音")

    def _roundtrip(self):
        """无参数；通过模型门面合成并识别，所有出口均清理独占的临时音频。"""
        hub = self._hub()
        hub.ensure_service("tts")
        started = time.monotonic()
        audio, fmt = hub.client("tts").synthesize("欣爱语音自检，今天也要顺利。")
        tts_seconds = round(time.monotonic() - started, 1)
        if fmt not in ("wav", "mp3", "ogg", "flac", "pcm"):
            raise ValueError("模型返回未知音频格式")
        with tempfile.TemporaryDirectory(prefix="synlove-voice-probe-") as folder:
            path = Path(folder) / ("roundtrip." + fmt)
            path.write_bytes(audio)
            hub.ensure_service("asr")
            started = time.monotonic()
            result = hub.client("asr").transcribe(str(path), language="zh")
            asr_seconds = round(time.monotonic() - started, 1)
        heard = str((result or {}).get("text") or "").strip()
        ok = len(audio) > 2000 and len(heard) >= 2
        return ProbeResult("voice-roundtrip", "语音合成→识别往返", ok,
                           "合成 %d 字节/%.1fs；识别 %d 字/%.1fs" %
                           (len(audio), tts_seconds, len(heard), asr_seconds),
                           {"bytes": len(audio), "characters": len(heard), "asr_seconds": asr_seconds},
                           category="语音")
