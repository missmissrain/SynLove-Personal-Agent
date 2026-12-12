"""功能：为屏幕观察命令保留有界内存结果，阻止图像和桌面状态进入SQLite结果日志。

注册参数ttl默认180秒，limit默认256项；调用方仍持久化命令ID保证不重复执行。
到期或重启只返回结果已释放，不自动重新截屏。
"""
import time
from collections import OrderedDict


class TransientResults:
    """在调用方数据库锁内使用的短期结果表，不写磁盘。"""

    def __init__(self, ttl=180, limit=256):
        """ttl为内存秒数，limit为条目上限；默认覆盖一次分块截图回传。"""
        self.ttl, self.limit, self.items = ttl, limit, OrderedDict()

    def store_result(self, key, value):
        """key为已登记命令ID，value为结果；返回可持久化的无内容占位符。"""
        self.items[key] = (time.monotonic() + self.ttl, value)
        self.prune_results()
        return {"ok": False, "released": True, "error": "观察结果只在短期内存可用"}

    def read_result(self, key, fallback):
        """key为结果ID，fallback为无内容占位符；到期不复用旧图像。"""
        self.prune_results()
        return self.items[key][1] if key in self.items else fallback

    def prune_results(self):
        """无参数；删除到期和超额引用，确保最多limit项。"""
        now = time.monotonic()
        for key, (until, _) in list(self.items.items()):
            if until < now:
                del self.items[key]
        while len(self.items) > self.limit:
            self.items.popitem(last=False)

    def release_result(self, key):
        """key为已确认上报的命令ID；主动释放内存图像块。"""
        self.items.pop(key, None)
