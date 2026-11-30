"""功能：插件注册声明，集中描述能力、MCP 工具和技能引用。
实现：仅保存清单元数据，不 import 插件代码。
注册参数：tools 和 skills 默认空列表，enabled 控制是否进入 MCP 目录。
"""


class PluginManifest:
    """一个插件的声明。"""

    def __init__(self, name, version, entry, capabilities, enabled, description="", tools=None, skills=None):
        """name/version/entry 为身份与入口；capabilities/tools/skills 为注册元数据。"""
        if (not isinstance(enabled, bool)
                or (tools is not None and not isinstance(tools, list))
                or (skills is not None and not isinstance(skills, list))):
            raise ValueError("enabled 必须为布尔值，tools/skills 必须为数组")
        self.name, self.version, self.entry = name, version, entry
        self.capabilities, self.enabled, self.description = list(capabilities), enabled, description
        self.tools, self.skills = tools or [], skills or []

    def as_dict(self):
        """无参数；返回供目录展示的完整注册声明。"""
        return {key: getattr(self, key) for key in
                ("name", "version", "entry", "capabilities", "enabled", "description", "tools", "skills")}
