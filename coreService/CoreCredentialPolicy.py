"""功能：Core管理已退役的通道凭据引用，不读取Channels私有文件。
实现：固定旧引用加显式迁移清单；只清理明确属于旧通道的名称，不猜测或删除无关凭据。
注册参数：root为Core工程根；清单默认config/core/RetiredChannelRefs.json。
"""
import json
import re
from pathlib import Path


class CoreCredentialPolicy:
    """Core自身凭据退役策略的唯一读取入口。"""

    DEFAULTS = ("WEIXIN_ILINK_BOT_TOKEN", "QQ_BOT_CLIENT_SECRET")
    PROTECTED = frozenset("SYNLOVE_%s_API_KEY" % name for name in (
        "CORE", "CHANNELS", "FACTS", "PLUGINS", "MODELHUB", "PROACTIVE", "TERMINAL", "BACKEND", "MEMORY"))

    def __init__(self, root):
        """root为Core工程根；不接受其他服务的私有凭据路径。"""
        self.path = Path(root) / "config/core/RetiredChannelRefs.json"

    @staticmethod
    def validate_refs(refs):
        """refs为显式名称列表；校验环境变量格式，拒绝模型代理或公共服务鉴权名称。"""
        if (not isinstance(refs, list) or len(refs) > 128 or any(not isinstance(ref, str)
                or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", ref)
                or ref.startswith("SYNLOVE_MODEL_PROXY_") or ref in CoreCredentialPolicy.PROTECTED for ref in refs)):
            raise ValueError("Core通道退役引用无效")
        return list(dict.fromkeys(refs))

    def retired_refs(self):
        """无参数；返回固定与显式迁移引用；损坏清单明确失败，禁止静默忽略旧凭据。"""
        if not self.path.is_file():
            return list(self.DEFAULTS)
        value = json.loads(self.path.read_text(encoding="utf-8-sig"))
        if not isinstance(value, dict) or value.get("version") != 1:
            raise ValueError("Core通道退役清单无效")
        return list(dict.fromkeys([*self.DEFAULTS, *self.validate_refs(value.get("refs"))]))
