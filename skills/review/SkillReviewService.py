"""功能：技能复盘服务的编排类——间隔判定、单实例锁、心跳与水位收尾。

实现：只负责"这一轮要不要跑、怎么收尾"，真正的取素材与评审交给
     skills.review.skillReviewer；通过注入模块对象访问既有能力，
     以便测试仍可替换 ROOT 与 skillReviewer，不复制第二份 SQL 或模型调用。
注册参数：root 为仓库根；config 为 skillReviewConfig；module 可注入被替换的模块（默认自身模块）。
默认 notify 取配置 notifyQQ；默认 intervalHours 72；默认 lockStaleSeconds 6 小时。
"""

import importlib
import json
import time
from pathlib import Path


class SkillReviewService:
    """技能复盘的唯一编排入口；CLI 只做参数解析后调用本类。"""

    def __init__(self, root, config, module=None):
        """root 为仓库根；config 为配置映射；module 为可注入的服务模块。"""
        self.root = Path(root)
        self.config = config
        self._module = module or importlib.import_module("skills.skillReviewService")

    def module(self):
        """无参数；返回被注入的服务模块（测试可替换）。"""
        return self._module

    def run_once(self, dry_run=False, since_hours=None, notify=None):
        """dry_run 只校验不落盘；since_hours 覆盖回看窗口；notify 控制是否推送结果。

        返回 {"ok": True, "skipped": 原因} 或评审结果；抢不到锁视为正常跳过。
        """
        module = self._module
        cfg = self.config
        if notify is None:
            notify = bool(cfg.get("notifyQQ", False))
        iteration = self.root / "config/nightlyMaintenance.json"
        if iteration.is_file():
            settings = json.loads(iteration.read_text(encoding="utf-8-sig"))
            if not settings.get("skillEnabled", True):
                return {"ok": True, "skipped": "disabled_in_gui"}
        if since_hours is None and not dry_run:
            skipped = self._skip_by_interval(cfg)
            if skipped is not None:
                return skipped
        lock = module.runLock(cfg.get("lockFile"),
                              stale_seconds=int(cfg.get("lockStaleSeconds", 6 * 3600)))
        if not lock.acquire():
            holder = lock.holder()
            module.log(cfg.get("logFile"),
                       "已有一轮在跑（pid=%s，起始 %s），本轮跳过" % (holder.get("pid"),
                                                                   holder.get("acquired_text")))
            return {"ok": True, "skipped": "locked"}
        try:
            module.write_heartbeat(cfg, dry_run)
            return module._review_once(cfg, dry_run=dry_run, since_hours=since_hours, notify=notify)
        finally:
            if not dry_run:
                module.FILE_WRITER.write_text(cfg.get("heartbeatFile"), json.dumps({
                    "pid": module.os.getpid(), "running": False,
                    "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                }, ensure_ascii=False))
            lock.release()

    def _skip_by_interval(self, cfg):
        """cfg 为配置；未到间隔返回跳过结果，可执行返回 None。"""
        module = self._module
        previous = module.FILE_WRITER.read_json(cfg.get("stateFile"))
        last_run = previous.get("last_ok_at") or previous.get("last_run_at")
        interval_hours = max(1, int(cfg.get("intervalHours", 72)))
        if not last_run:
            return None
        try:
            elapsed = time.time() - time.mktime(time.strptime(last_run, "%Y-%m-%d %H:%M:%S"))
        except (TypeError, ValueError, OverflowError):
            module.log(cfg.get("logFile"), "旧的复盘时间格式无效，本轮按可执行处理")
            return None
        if elapsed >= interval_hours * 3600:
            return None
        remaining = round((interval_hours * 3600 - elapsed) / 3600, 1)
        module.log(cfg.get("logFile"),
                   "未到复盘间隔（%s 小时），本轮跳过，还需 %s 小时" % (interval_hours, remaining))
        return {"ok": True, "skipped": "interval", "nextAfterHours": remaining}
