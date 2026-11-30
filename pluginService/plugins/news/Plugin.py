"""功能：新闻插件的计划配置与摘要任务入口。
实现：计划交所属服务的 ScheduleStore；摘要执行统一走 kernel.process.ProcessManager，
新闻采集、筛选与记录由插件内部流水线完成。
注册参数：root 为项目根；executor 可注入进程执行器；默认使用项目根目录。
"""

import sys
from pathlib import Path

from kernel.process.ProcessManager import ProcessManager
from microServices.ScheduleStore import ScheduleStore
from pluginService.plugins.news.config.NewsConfig import NewsConfig


class Plugin:
    """新闻能力的统一插件入口。"""

    def __init__(self, root=None, executor=None):
        """root 为项目根；executor 为进程执行器，默认使用共享 ProcessManager。"""
        self.root = Path(root) if root else Path(__file__).resolve().parents[3]
        self.executor = executor or ProcessManager(self.root)

    def capabilities(self):
        """无参数；返回插件能力名。"""
        return ["news"]

    def handle(self, action, payload):
        """action 为 schedule/run；payload 为对应参数；返回 MCP 可渲染结果。"""
        if action == "schedule":
            return ScheduleStore(self.root).configure(payload, NewsConfig(self.root))
        if action == "run":
            return self._run(payload)
        raise ValueError("未知新闻动作：" + str(action))

    def _run(self, payload):
        """payload 含 dry_run/limit；执行新闻流水线并压缩输出。"""
        command = [sys.executable, "-X", "utf8", "-m", "pluginService.plugins.news.RunDigest"]
        if payload.get("dry_run"):
            command.append("--dry-run")
        if "limit" in payload:
            command.append("--limit=" + str(int(payload["limit"])))
        result = self.executor.run(command, cwd=self.root, timeout=900)
        output = ((result.stdout or b"") + (result.stderr or b"")).decode("utf-8", "replace")
        if result.returncode:
            raise RuntimeError("新闻摘要失败：" + output[-4000:])
        return {"content": [{"type": "text", "text": output[-4000:] or "新闻摘要完成"}]}
