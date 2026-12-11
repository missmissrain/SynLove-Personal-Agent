"""功能：主动服务统一选择欣爱的动作并发布当前动作状态。
实现：读取唯一动作清单，按明确选择或关键词规则决定动作，原子保存连续编号。
注册参数：root 为项目根；清单默认 proactive/ActionManifest.json，状态默认 runtime/avatarAction.json。
"""
import json
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from kernel.storage.AtomicJson import AtomicJson
class AvatarActionRegistry:
    """动作选择与当前状态的唯一业务入口。"""
    PRIORITY = ("伸手安慰", "缩肩后退害怕", "睁眼捂嘴惊讶", "叉腰皱眉生气",
                "闭眼拍手开心", "挥手打招呼", "托下巴思考", "侧耳倾听",
                "摊开单手困惑", "低头碰指害羞", "抬手拭泪伤心", "双臂张开掌心朝上")
    def __init__(self, root):
        """root 为项目根；校验清单并读取现有动作状态，不创建第二份清单。"""
        self.root = Path(root)
        self.path = self.root / "runtime/avatarAction.json"
        self.manifest = json.loads((self.root / "proactive/ActionManifest.json").read_text(encoding="utf-8-sig"))
        self.actions = {row["name"]: row for row in self.manifest["actions"]}
        self.default = self.manifest["defaultAction"]
        if self.default not in self.actions: raise ValueError("默认动作未注册")
        self.lock = RLock()
        self.state = self.read_state()

    def read_state(self):
        """无参数；读取已有编号与动作，损坏或过期动作退回安全默认值。"""
        try:
            state = json.loads(self.path.read_text(encoding="utf-8-sig"))
            if state.get("action") in self.actions and type(state.get("requestId")) is int:
                return state
        except (OSError, ValueError, AttributeError):
            pass
        return {"action": self.default, "reason": "启动默认动作", "requestId": 0,
                "updatedAt": datetime.now(timezone.utc).isoformat()}

    def write_state(self, action, reason):
        """action 为已注册动作；reason 为选择理由；递增请求编号后原子保存。"""
        with self.lock:
            name = action if action in self.actions else self.default
            state = {"action": name, "reason": str(reason)[:160],
                     "requestId": self.state["requestId"] + 1,
                     "updatedAt": datetime.now(timezone.utc).isoformat()}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            AtomicJson.write(self.path, state)
            self.state = state
            return {"ok": True, **state, "metadata": self.actions[name]}

    def choose_action(self, body):
        """body 为动作名或对话文本、情绪和意图；输出已注册动作及保存后的编号。"""
        if not isinstance(body, dict): raise ValueError("动作请求必须是对象")
        explicit = str(body.get("action") or body.get("aiAction") or "").strip()
        if explicit in self.actions: return self.write_state(explicit, "主模型明确选择")
        text = " ".join(str(body.get(key) or "") for key in ("text", "reply", "emotion", "intent")).lower()
        for action in self.PRIORITY:
            match = next((word for word in self.actions[action]["tags"] if word in text), None)
            if match and action in self.actions: return self.write_state(action, "规则命中：" + match)
        return self.write_state(self.default, "没有可靠语义命中，保持基础动作")

    def snapshot(self):
        """无参数；发布清单与当前状态，供 GUI 播放器读取。"""
        with self.lock:
            return {"ok": True, "current": dict(self.state), "defaultAction": self.default,
                    "selection": self.manifest["selection"], "actions": self.manifest["actions"]}
