"""功能：新闻插件的计划配置与摘要任务入口。
实现：计划交所属服务的 NewsSchedule；摘要执行统一走 kernel.process.ProcessManager，
新闻采集、筛选与记录由插件内部流水线完成。
注册参数：root 为项目根；executor 可注入进程执行器；默认使用项目根目录。
"""

import os
import sys
from pathlib import Path

from kernel.process.ProcessManager import ProcessManager
from pluginService.plugins.news.NewsSchedule import NewsSchedule
from pluginService.plugins.news.config.NewsConfig import NewsConfig
from pluginService.plugins.news.store.NewsStore import NewsStore


class Plugin:
    """新闻能力的统一插件入口。"""

    def __init__(self, root=None, executor=None, config=None):
        """root 为业务数据根；executor 为进程执行器；config 为目录登记的数据与配置路径。"""
        self.root = Path(root) if root else Path(__file__).resolve().parents[3]
        self.executor = executor
        self.config = config or {}
        self.state = self.root / (self.config.get("dataDir") or os.environ.get("SYNLOVE_SERVICE_DATA_DIR")
                                  or "runtime/microServices/digest")
        self.business = self.root / (self.config.get("businessConfigPath") or os.environ.get("SYNLOVE_DIGEST_CONFIG")
                                     or "newsDigest/config/newsDigest.json")
        self.database = self.root / (self.config.get("databasePath") or os.environ.get("SYNLOVE_DIGEST_DB")
                                     or "runtime/newsDigest.db")

    def capabilities(self):
        """无参数；返回插件能力名。"""
        return ["news"]

    def handle(self, action, payload):
        """action 为计划、执行或内部快照；payload 为对应参数。"""
        if action == "snapshot":
            return {"events": NewsStore.push_snapshot(self.root, self.database),
                    "schedule": NewsSchedule(self.root, self.state / "schedule.sqlite", read_only=True).snapshot()}
        if action == "schedule":
            return NewsSchedule(self.root, self.state / "schedule.sqlite").configure(
                payload, NewsConfig(self.root, self.business))
        if action == "claim_due":
            return {"key": NewsSchedule(self.root, self.state / "schedule.sqlite").claim_due()}
        if action == "confirm_enqueued":
            NewsSchedule(self.root, self.state / "schedule.sqlite").confirm_enqueued(payload["key"])
            return {"ok": True}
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
        code = Path(__file__).resolve().parents[3]
        env = {**os.environ, "SYNLOVE_NEWS_DATA_ROOT": str(self.root),
               "SYNLOVE_DIGEST_DB": str(self.database),
               "SYNLOVE_DIGEST_CONFIG": str(self.business),
               "SYNLOVE_DIGEST_LOG": str(self.state / "digest.log"),
               "SYNLOVE_SERVICE_DATA_DIR": str(self.state),
               "PYTHONPATH": str(code) + os.pathsep + os.environ.get("PYTHONPATH", "")}
        result = (self.executor or ProcessManager(self.root)).run(command, cwd=self.root, env=env, timeout=900)
        output = ((result.stdout or b"") + (result.stderr or b"")).decode("utf-8", "replace")
        if result.returncode:
            raise RuntimeError("新闻摘要失败：" + output[-4000:])
        return {"content": [{"type": "text", "text": output[-4000:] or "新闻摘要完成"}]}
