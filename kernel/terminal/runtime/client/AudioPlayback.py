"""功能：接收签名链路上的TTS分块，核验WAV后在当前电脑默认音频设备播放。

注册参数root为终端运行目录、player为可注入测试播放器、audio_pauser为监听音频隔离器；
默认最多8MiB、120秒PCM。
只访问自有audioPlayback目录，不接受路径或网络地址，播放完成才返回played。
"""
import base64
import hashlib
import io
import json
import re
import time
import wave
from pathlib import Path


class AudioPlayback:
    """提供独立于音乐、麦克风和模型的本机语音播放能力。"""

    def __init__(self, root, player=None, audio_pauser=None):
        """root为私有运行目录；player接收完整WAV字节；audio_pauser用于临时让TTS通过。"""
        self.root = Path(root) / "audioPlayback"
        self.player = player or self._play_wav
        self.audio_pauser = audio_pauser

    def run_request(self, args):
        """args含audioId、action及分块；验证会话内容不可变，拒绝跨路径及超限数据。"""
        ident = args.get("audioId", "")
        if not isinstance(ident, str) or not re.fullmatch("[a-f0-9]{32}", ident):
            raise ValueError("语音播放标识无效")
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / (ident + ".json")
        audio = self.root / (ident + ".wav")
        action = args.get("action")
        if action == "stop":
            if path.exists():
                meta = json.loads(path.read_text("utf-8"))
                if meta["state"] != "uploading":
                    return {"ok": True, "state": meta["state"]}
                self._discard_upload(path, audio)
            return {"ok": True, "state": "stopped"}
        if action == "begin":
            size, sha = args.get("size"), args.get("sha256", "")
            if type(size) is not int or not 44 < size <= 8388608 or not re.fullmatch("[a-f0-9]{64}", str(sha)):
                raise ValueError("语音大小或摘要无效")
            if path.exists():
                meta = json.loads(path.read_text("utf-8"))
                if meta["size"] != size or meta["sha256"] != sha:
                    raise ValueError("语音内容不可变更")
                return {"ok": True, "state": meta["state"]}
            meta = {"size": size, "sha256": sha, "received": 0, "state": "uploading"}
            audio.write_bytes(b"")
            self._save_meta(path, meta)
            return {"ok": True, "state": "uploading"}
        meta = json.loads(path.read_text("utf-8"))
        if action == "write":
            offset, data = args.get("offset"), args.get("data")
            if type(offset) is not int or offset < 0 or not isinstance(data, str) or len(data) > 21848:
                raise ValueError("语音分块无效")
            raw = base64.b64decode(data, validate=True)
            if not 0 < len(raw) <= 16384 or offset + len(raw) > meta["size"]:
                raise ValueError("语音分块越界")
            if offset < meta["received"]:
                with audio.open("rb") as file:
                    file.seek(offset)
                    if file.read(len(raw)) != raw:
                        raise ValueError("语音分块不可覆盖")
            elif meta["state"] == "uploading" and offset == meta["received"]:
                with audio.open("r+b") as file:
                    file.seek(offset)
                    file.write(raw)
                meta["received"] += len(raw)
                self._save_meta(path, meta)
            else:
                raise ValueError("语音分块顺序错误")
            return {"ok": True, "received": meta["received"]}
        if action != "play":
            raise ValueError("未知语音播放操作")
        expires = args.get("notAfter")
        if expires is not None:
            if type(expires) not in (int, float):
                raise ValueError("播音已经过期")
            if time.time() >= expires:
                if meta["state"] == "uploading":
                    self._discard_upload(path, audio)
                raise ValueError("播音已经过期")
        if args.get("requireActive") is True:
            from kernel.terminal.runtime.client.DesktopState import DesktopState
            state = DesktopState().read_state()
            expires = args.get("notAfter")
            if (type(expires) not in (int, float) or time.time() >= expires
                    or state.get("locked") is not False or state.get("idleSeconds") is None
                    or state["idleSeconds"] > 120):
                raise ValueError("主动播音到期或终端已不活跃")
        if meta["state"] == "played":
            return {"ok": True, "state": "played", "duplicate": True}
        if meta["state"] != "uploading":
            raise ValueError("上次播放未确认完成，不自动重播")
        raw = audio.read_bytes()
        if len(raw) != meta["size"] or hashlib.sha256(raw).hexdigest() != meta["sha256"]:
            raise ValueError("语音完整性核验失败")
        with wave.open(io.BytesIO(raw), "rb") as file:
            duration = file.getnframes() / file.getframerate()
            if file.getnchannels() not in (1, 2) or file.getsampwidth() != 2 or not 0 < duration <= 120:
                raise ValueError("语音格式或时长不支持")
        meta["state"] = "playing"
        self._save_meta(path, meta)
        self._play_with_audio_focus(raw)
        meta["state"] = "played"
        self._save_meta(path, meta)
        audio.unlink()
        return {"ok": True, "state": "played", "durationMillis": round(duration * 1000)}

    @staticmethod
    def _discard_upload(path, audio):
        """path 和 audio 为尚未播放的会话元数据及音频文件，先删除音频再删除记录。"""
        audio.unlink(missing_ok=True)
        path.unlink()

    def _play_with_audio_focus(self, raw):
        """raw为已核验WAV；播放TTS时临时恢复系统音频，结束后重新隔离外部播放。"""
        paused = bool(self.audio_pauser and self.audio_pauser.status().get("paused"))
        if paused:
            self.audio_pauser.resume()
        try:
            self.player(raw)
        finally:
            if paused:
                self.audio_pauser.pause()

    def _save_meta(self, path, meta):
        """path为自有元数据、meta为当前进度；原子落盘，重启后不盲目重播。"""
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(meta), encoding="utf-8")
        temp.replace(path)

    def _play_wav(self, raw):
        """raw为已核验PCM WAV；使用当前用户的默认音频设备同步播放，异常不回报完成。"""
        import winsound
        winsound.PlaySound(raw, winsound.SND_MEMORY | winsound.SND_NODEFAULT)
