"""功能：一次性将旧新闻配置中的提醒推送设置迁成独立提醒配置，不覆盖已有配置。
实现：提醒插件首次调度时以文件锁保护初始化；之后只读独立配置。
注册参数：root为旧数据根，ensure_config的path默认reminders/config/reminderConfig.json。
"""
import json
import os
from pathlib import Path
from kernel.process.ServiceLease import ServiceLease


class LegacyReminderSettings:
    """只迁移本地设置，不启动调度、不操作数据库或通知。"""

    def __init__(self, root):
        """root为迁移数据根；不会从相邻仓库猜测配置。"""
        self.root = Path(root)

    def ensure_config(self, path=None):
        """path为独立配置目标；存在则原样保留，缺失时快照旧push设置并返回目标路径。"""
        target = Path(path) if path else self.root / 'reminders/config/reminderConfig.json'
        lock = ServiceLease(str(target) + '.migration.lock').acquire()
        try:
            if target.exists():
                if not target.is_file():
                    raise ValueError('提醒配置路径不是文件')
                return target
            old = self.root / 'newsDigest/config/newsDigest.json'
            data = json.loads(old.read_text(encoding='utf-8-sig')) if old.is_file() else {}
            if not isinstance(data, dict):
                raise ValueError('旧提醒配置无效，不能静默启用推送')
            push = data.get('push') or {}
            if not isinstance(push, dict) or not isinstance(push.get('enabled', True), bool):
                raise ValueError('旧提醒push配置无效，不能静默启用推送')
            with target.open('x', encoding='utf-8') as handle:
                json.dump({'push': push}, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            return target
        finally:
            lock.close()
