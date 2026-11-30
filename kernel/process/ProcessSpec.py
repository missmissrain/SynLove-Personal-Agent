"""功能：保存进程启动声明，与生命周期管理分文件。

实现：规范化名称、命令、工作目录、环境和日志路径。
注册参数：name 与 command 必填；cwd、env、log_path 默认 None，由管理器补默认值。
"""


class ProcessSpec:
    """一条进程的启动参数。"""

    def __init__(self, name, command, cwd=None, env=None, log_path=None):
        """name 为标识，command 为参数列表；其余可选参数指定目录、环境和日志。"""
        self.name = str(name)
        self.command = list(command)
        self.cwd = str(cwd) if cwd else None
        self.env = dict(env) if env else None
        self.log_path = str(log_path) if log_path else None
