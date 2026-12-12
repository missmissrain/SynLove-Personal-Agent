"""
功能：TTS 命令行经 Models 合成音频，可将音频交给 Channels 投送 QQ。
实现：模型地址与凭据读统一目录；QQ 目标和发送器仅由 Channels 持有。
注册参数：文本必填；--send 默认为空，--voice 默认 tiantian2，--max-chars 默认 120。

用法：
    python tools\\speak.py "你好，我是欣爱。" --instruction "温柔自信的年轻女性" --cfg-scale 4
    ... --send qq                 # 合成后交付 Channels，作为 QQ 语音条发送
    ... --max-chars 80            # 每段更短（更快、更稳）

行为：
- managed 模式按需启动本机服务；external 模式只访问配置的地址；
- 长文本自动按句切段合成再拼接，避免显存/质量一起崩；
- 音频下载到本机 runtime/tts；托管服务空闲退出释放显存。
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.process.ProcessManager import ProcessManager
from kernel.transport.BinaryHttpClient import BinaryHttpClient
from kernel.security.ServiceCredential import ServiceCredential
from services.ModelHub import ModelHub
LOG = ROOT / "runtime" / "tts-service.log"

FFMPEG = os.environ.get("FFMPEG") or "ffmpeg"

VOICES = {
    "tiantian": "十七八岁的甜妹，声音软糯清甜，语速稍快，尾音轻轻上扬，带一点撒娇感，普通话标准。",
    "tiantian2": "二十岁出头的少女，嗓音清亮甜美，说话轻快俏皮，尾音带笑，像在跟喜欢的人聊天。",
    "yuanqi": "元气满满的少女，声音明亮有活力，语速轻快，情绪饱满，吐字干净利落。",
    "wenrou": "温柔自信的年轻女性，声音清晰，语气亲切，表达轻快而富有感染力。",
    "zhixing": "二十五六岁的知性女性，声音沉稳温柔，语速中慢，吐字清晰，不疾不徐。",
}




def wav_to_mp3(wav_path):
    """wav → mp3（QQ 语音条用 mp3 实测可正常显示）。"""
    mp3_path = str(Path(wav_path).with_suffix(".mp3"))
    result = ProcessManager(ROOT).run(
        [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", wav_path,
         "-codec:a", "libmp3lame", "-b:a", "64k", mp3_path],
    )
    if result.returncode != 0 or not Path(mp3_path).is_file():
        detail = (result.stderr or b"").decode("utf-8", "replace")[:200]
        raise RuntimeError(f"ffmpeg 转 mp3 失败：{detail}")
    return mp3_path


def send_qq_voice(path):
    """path 为本地 mp3/wav；将音频交付 Channels，由通道服务读取目标并发送。"""
    audio = Path(path)
    if not audio.is_file() or not 0 < audio.stat().st_size <= 8 * 1024 * 1024:
        raise ValueError("QQ 语音文件不存在或超过 8 MiB")
    mime = {".mp3": "audio/mpeg", ".wav": "audio/wav"}.get(audio.suffix.lower())
    if mime is None:
        raise ValueError("QQ 语音仅支持 mp3 或 wav")
    cfg = ServiceCatalog(root=ROOT).get_service("channels")
    base = cfg["baseURL"].rstrip("/").removesuffix("/v1")
    if not BinaryHttpClient.is_loopback(base):
        raise RuntimeError("QQ 语音上传仅允许连接本机 Channels 服务")
    token = ServiceCredential.resolve_key(cfg)
    headers = {"Authorization": "Bearer " + token} if token else {}
    response, _ = BinaryHttpClient(base, timeout=110, headers=headers).request(
        "/v1/outbound/qq-voice", audio.read_bytes(), mime, limit=65536)
    result = json.loads(response)
    value = result.get("value")
    if (result.get("ok") is not True or result.get("service") != "channels" or
            result.get("protocol") != 1 or not isinstance(value, dict) or value.get("ok") is not True):
        raise RuntimeError("Channels 语音发送回执无效")
    return value


def main(argv):
    """入口。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("text")
    parser.add_argument("--voice", default="tiantian2", help="音色预设（默认 tiantian2）：tiantian/tiantian2/yuanqi/wenrou/zhixing")
    parser.add_argument("--instruction", default=None, help="自定义音色描述（优先于 --voice）")
    parser.add_argument("--ref-audio", default=None)
    parser.add_argument("--ref-text", default=None)
    parser.add_argument("--cfg-scale", type=float, default=4.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--max-chars", type=int, default=120, help="每段最大字数")
    parser.add_argument("--idle-seconds", type=int, default=300, help="兜底：万一没退出，闲置多久强制退")
    parser.add_argument("--send", choices=["qq"], default=None, help="合成后发到 QQ（语音条）")
    args = parser.parse_args(argv)

    instruction = args.instruction or VOICES.get(str(args.voice or "")) or VOICES["tiantian2"]
    options = {
        "instruction": instruction,
        "refText": args.ref_text,
        "cfgScale": args.cfg_scale,
        "seed": args.seed,
        "maxChars": args.max_chars,
    }
    started = time.time()
    try:
        registry = ServiceCatalog(root=ROOT)
        hub = ModelHub(registry)
        cfg = hub.service("tts")
        if args.instruction and cfg.get("dialect") != "breeze":
            raise ValueError("--instruction 为 Breeze 扩展；标准服务请在 serviceConfig.json 配置 voice")
        if args.ref_audio:
            import base64
            ref = Path(args.ref_audio)
            if ref.stat().st_size > 2 * 1024 * 1024:
                raise ValueError("参考音频不能超过 2 MiB")
            options["refAudioBase64"] = base64.b64encode(ref.read_bytes()).decode("ascii")
        hub.ensure_service("tts", args.idle_seconds, args.max_chars)
        audio, fmt = hub.client("tts").synthesize(args.text, **options)
        import uuid
        out = ROOT / "runtime" / "tts"
        out.mkdir(parents=True, exist_ok=True)
        if fmt not in ("wav", "mp3", "opus", "aac", "flac", "pcm"):
            raise ValueError("不支持的音频输出格式")
        wav_path = str(out / (uuid.uuid4().hex + "." + fmt))
        Path(wav_path).write_bytes(audio)
    except (TimeoutError, OSError, RuntimeError, ValueError) as error:
        print(f"合成失败：{error}（日志 {LOG}）")
        return 1

    print(f"用时 {time.time() - started:.1f}s  音频 {len(audio)} 字节")
    print(wav_path)

    if args.send == "qq" and wav_path:
        try:
            mp3 = wav_path if Path(wav_path).suffix.lower() == ".mp3" else wav_to_mp3(wav_path)
        except RuntimeError as error:
            print(f"转 mp3 失败，改发 wav：{error}")
            mp3 = wav_path
        try:
            result = send_qq_voice(mp3)
            print(("已发送到 QQ：" if result.get("state") == "delivered" else "Channels 已接收：")
                  + str(result.get("id", "")))
        except Exception as error:  # noqa: BLE001
            print(f"发送到 QQ 失败：{type(error).__name__}: {error}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
