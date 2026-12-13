"""功能：为Core生成独立会话入口及旧静态通道退役patch。
实现：仅扫描Core自身的配置节点，追加禁用项；不执行JS、不修改用户人格或通道凭据。
注册参数：root为工程根，profile为旧自定义patch，home为Core运行目录。
"""
from pathlib import Path

import yaml
from yaml.nodes import MappingNode, ScalarNode, SequenceNode

from kernel.storage.AtomicJson import AtomicJson


class CoreRuntimeRegistration:
    """生成附加装配层，不创建第二个业务服务。"""

    def __init__(self, root, profile, home):
        """root/profile/home分别为工程、已选patch及Core私有运行根。"""
        self.root = Path(root)
        self.profile = Path(profile)
        self.home = Path(home)

    def _channel_entries(self, node):
        """node为未执行表达式的YAML树；枚举Core配置内旧平台插件的显式ID。"""
        if isinstance(node, SequenceNode):
            for item in node.value:
                yield from self._channel_entries(item)
        elif isinstance(node, MappingNode):
            fields = {key.value: value for key, value in node.value if isinstance(key, ScalarNode)}
            name, identity = fields.get("name"), fields.get("id")
            if (isinstance(name, ScalarNode) and
                    name.value in ("@deepseek-ai/dsh-webhook-weixin", "@deepseek-ai/dsh-webhook-qq")):
                if not isinstance(identity, ScalarNode) or not identity.value:
                    raise ValueError("旧通道配置缺少显式ID，无法安全退役静态加载")
                yield identity.value, name.value
            for key in ("insert", "config"):
                if key in fields:
                    yield from self._channel_entries(fields[key])

    def build_patch(self):
        """无参数；原子发布追加patch，旧profile内容及非通道插件保持原样。"""
        entries = {"webhook-weixin": "@deepseek-ai/dsh-webhook-weixin",
                   "webhook-qq": "@deepseek-ai/dsh-webhook-qq"}
        for path in (self.profile, self.home / "cordis.patch.yml",
                     self.home / "profiles/web/cordis.patch.yml"):
            if path.is_file():
                node = yaml.compose(path.read_text(encoding="utf-8-sig"), Loader=yaml.SafeLoader)
                entries.update(self._channel_entries(node))
        rows = [{"id": identity, "name": name, "disabled": True} for identity, name in entries.items()]
        entry = self.root / "backend/packages/core/synlove-core/lib/index.js"
        rows.append({"insert": [{"id": "synlove-core-conversation", "name": entry.resolve().as_uri(),
                                  "config": {"root": str(self.root.resolve())}}]})
        path = self.root / "runtime/core/CoreConversation.patch.yml"
        path.parent.mkdir(parents=True, exist_ok=True)
        AtomicJson.write(path, rows)
        return path
