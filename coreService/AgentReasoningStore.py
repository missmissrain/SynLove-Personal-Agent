"""功能：Core 所属的主子人格思考强度配置。
实现：校验固定角色和档位，原子写入供 Harness 每轮读取的 JSON。
注册参数：root 为项目根；缺失文件默认两角色 low。"""
import json
import shutil
import time
from pathlib import Path
from threading import RLock
from kernel.storage.AtomicJson import AtomicJson

class AgentReasoningStore:
    """思考强度的唯一写入方。"""
    LEVELS = ("low", "medium", "high", "xhigh", "max")
    ROLES = ("presenter", "worker")
    def __init__(self, root):
        """root 为 Core 项目根目录；构造时不读写配置。"""
        self.path = Path(root) / "config/agentReasoning.json"
        self.lock = RLock()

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

    def save_setting(self, role, value):
        """role 为 presenter/worker；value 为允许档位；保留另一角色并原子保存。"""
        if role not in self.ROLES or value not in self.LEVELS:
            raise ValueError("未知角色或思考强度")
        with self.lock:
            data = self.read_config()
            data[role] = value
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.is_file():
                shutil.copy2(self.path, str(self.path) + ".bak-" + str(time.time_ns()))
                for old in sorted(self.path.parent.glob(self.path.name + ".bak-*"))[:-5]:
                    old.unlink()
            AtomicJson.write(self.path, data)
        return {"ok": True, "value": value, "note": "已保存，下一次模型调用生效"}
