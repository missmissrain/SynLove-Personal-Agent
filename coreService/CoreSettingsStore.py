"""功能：Core 独占 Harness 的思考强度与压缩设置。
实现：按角色维护 JSON 档位，按固定 preset 维护压缩阈值；写前备份并原子替换。
注册参数：root 为项目根；思考强度默认 low，preset 默认 weixin-lite。"""
import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock
from kernel.storage.AtomicJson import AtomicJson

class CoreSettingsStore:
    """Core 会话运行设置的唯一写入方。"""
    LEVELS = ("low", "medium", "high", "xhigh", "max")
    ROLES = ("presenter", "worker")
    def __init__(self, root):
        """root 为 Core 项目根目录；构造时不读写配置。"""
        self.root = Path(root)
        self.path = self.root / "config/agentReasoning.json"
        self.lock = RLock()
        self.name = os.environ.get("DSH_AGENT_PRESET", "weixin-lite")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", self.name): raise ValueError("preset 名无效")
        home = Path(os.environ.get("DSH_HOME") or self.root / "runtime/dsh")
        self.compaction_path = home / ".agent-presets" / self.name / "agent.cordis.yml"

    def read_config(self):
        """无参数；读取并校验两角色档位，缺省档位为 low。"""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            data = {}
        if not isinstance(data, dict) or any(data.get(role, "low") not in self.LEVELS for role in self.ROLES):
            raise ValueError("思考强度配置无效")
        return {role: data.get(role, "low") for role in self.ROLES}

    def list_controls(self):
        """无参数；返回控制台展示所需的两个角色及允许档位。"""
        data = self.read_config()
        labels = dict(zip(self.LEVELS, ("低 · low", "中 · medium", "高 · high", "很高 · xhigh", "最高 · max")))
        return [{"key": "reasoning." + role, "label": "主 Agent 思考强度" if role == "presenter" else "子 Agent 思考强度",
                 "kind": "select", "value": data[role],
                 "options": [{"value": value, "label": labels[value]} for value in self.LEVELS],
                 "help": "下一次模型调用生效；不影响正在生成的回复。模型不支持所选档位时使用该模型的默认设置。"}
                for role in self.ROLES]

    def save_reasoning(self, role, value):
        """role 为 presenter/worker；value 为允许档位；保留另一角色并原子保存。"""
        if role not in self.ROLES or value not in self.LEVELS:
            raise ValueError("未知角色或思考强度")
        with self.lock:
            data = self.read_config()
            data[role] = value
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.is_file():
                shutil.copy2(self.path, str(self.path) + ".bak-" + str(time.time_ns()) + "-" + uuid.uuid4().hex[:8])
                for old in sorted(self.path.parent.glob(self.path.name + ".bak-*"))[:-5]:
                    old.unlink()
            AtomicJson.write(self.path, data)
        return {"ok": True, "value": value, "note": "已保存，下一次模型调用生效"}

    def read_compaction(self):
        """无参数；返回 preset 中实际压缩值，不读取其他服务的模型配置。"""
        text = self.compaction_path.read_text(encoding="utf-8-sig")
        def number(key):
            """key 为允许的数值字段；返回 YAML 内首个有效十进制值。"""
            match = re.search(r"^[ \t]*" + key + r":[ \t]*(\d+)[ \t]*\r?$", text, re.M)
            return int(match[1]) if match else None
        return {"compressionBudget": number("compressionBudget"), "retainTokens": number("retainTokens"),
                "maxTokens": number("maxTokens"), "preset": self.name}
    def save_compaction(self, body):
        """body 含 compressionBudget/retainTokens；校验、备份后原子写入固定 preset。"""
        if not isinstance(body, dict): raise ValueError("压缩参数无效")
        values = []
        for key, low, high in (("compressionBudget", 4000, 4000000), ("retainTokens", 1000, 200000)):
            value = body.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
                raise ValueError(key + " 超出允许范围")
            values.append(int(value))
        with self.lock:
            raw = self.compaction_path.read_bytes()
            text = raw.decode("utf-8-sig")
            updated = text
            for key, value in zip(("compressionBudget", "retainTokens"), values):
                updated, count = re.subn(r"^([ \t]*" + key + r":[ \t]*)\d+[ \t]*(\r?)$",
                                         lambda match: match[1] + str(value) + match[2],
                                         updated, count=1, flags=re.M)
                if count != 1: raise ValueError("preset 缺少 " + key + "，未做修改")
            backup = Path(str(self.compaction_path) + ".bak-" + str(time.time_ns()) + "-" + uuid.uuid4().hex[:8])
            shutil.copy2(self.compaction_path, backup)
            temp = None
            try:
                with NamedTemporaryFile("wb", dir=self.compaction_path.parent, suffix=".tmp", delete=False) as stream:
                    temp = Path(stream.name)
                    stream.write(updated.encode("utf-8-sig") if raw.startswith(b"\xef\xbb\xbf") else updated.encode("utf-8"))
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp, self.compaction_path)
            finally:
                if temp is not None: temp.unlink(missing_ok=True)
            for old in sorted(self.compaction_path.parent.glob(self.compaction_path.name + ".bak-*"))[:-5]: old.unlink()
        return {"ok": True, "compressionBudget": values[0], "retainTokens": values[1],
                "note": "已写入 preset（含备份）。点「重载 preset」即可对下一个新会话生效"}
