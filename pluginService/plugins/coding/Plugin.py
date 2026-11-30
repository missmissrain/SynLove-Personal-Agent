"""功能：编码任务适配（Codex / OpenCode） 的插件入口（迁移期存根）。

实现：声明插件名、能力与当前实现所在模块（SOURCE）；真正迁移完成后由本文件
     直接实现 handle()，不再引用旧模块。
注册参数：无；由插件服务按 plugin.json 的 entry 加载本文件。
"""


class Plugin:
    """插件服务统一装载的入口类；迁移期只暴露能力声明。"""

    name = "coding"
    SOURCE = "microServices.CodingAdapter"

    def capabilities(self):
        """无参数；返回本插件提供的能力名列表。"""
        return ['coding']

    def handle(self, action, payload):
        """action/payload 为动作与参数；迁移完成前明确拒绝，避免静默不可用。"""
        raise NotImplementedError("插件尚未迁移到插件服务：" + self.name)
