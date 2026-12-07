"""功能：新闻插件的计划配置与摘要任务入口。
实现：计划交所属服务的 NewsSchedule；摘要执行统一走 kernel.process.ProcessManager，
新闻采集、筛选与记录由插件内部流水线完成。
注册参数：root 为项目根；executor 可注入进程执行器；默认使用项目根目录。
"""

import sys
from pathlib import Path

from kernel.process.ProcessManager import ProcessManager
from pluginService.plugins.news.NewsSchedule import NewsSchedule
from pluginService.plugins.news.config.NewsConfig import NewsConfig
from pluginService.plugins.news.store.NewsStore import NewsStore


class Plugin:
    """新闻能力的统一插件入口。"""

    def __init__(self, root=None, executor=None):
        """root 为项目根；executor 为进程执行器，默认使用共享 ProcessManager。"""
        self.root = Path(root) if root else Path(__file__).resolve().parents[3]
        self.executor = executor

    def capabilities(self):
        """无参数；返回插件能力名。"""
        return ["news"]

    def handle(self, action, payload):
        """action 为计划、执行或内部快照；payload 为对应参数。"""
        if action == "snapshot":
            return {"events": NewsStore.push_snapshot(self.root),
                    "schedule": NewsSchedule(self.root, read_only=True).snapshot()}
        if action == "schedule":
            return NewsSchedule(self.root).configure(payload, NewsConfig(self.root))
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
        result = (self.executor or ProcessManager(self.root)).run(command, cwd=self.root, timeout=900)
        output = ((result.stdout or b"") + (result.stderr or b"")).decode("utf-8", "replace")
        if result.returncode:
            raise RuntimeError("新闻摘要失败：" + output[-4000:])
        return {"content": [{"type": "text", "text": output[-4000:] or "新闻摘要完成"}]}
