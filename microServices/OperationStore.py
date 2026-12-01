"""功能：服务幂等请求的业务门面。

实现：持久化与事务统一委托 kernel/storage/OperationRepository；本类只保留兼容入口，
不直接导入 SQLite 或拼接 SQL。
注册参数：path 为服务专属操作库路径。
"""

from kernel.storage.OperationRepository import OperationRepository


class OperationStore:
    """按请求 ID 和摘要保存唯一操作；重启后不自动重复执行未完成的写操作。"""

    def __init__(self, path):
        """path 为服务专属数据库路径；不复用消息队列或提醒数据库。"""
        self.repository = OperationRepository(path)

    def begin(self, key, payload):
        """key为调用方稳定ID；payload为请求对象；同ID不同内容拒绝，重复返回已存状态。"""
        return self.repository.begin(key, payload)

    def finish(self, key, result, state="done"):
        """key为请求ID，result为响应，state为done/unknown；不确定的副作用禁止自动重放。"""
        self.repository.finish(key, result, state)

    def get(self, key):
        """key为请求ID；返回状态和结果，缺失返回None。"""
        return self.repository.get(key)

    def expire_results(self, cutoff):
        """cutoff为保留边界时间戳；只清理已完成结果正文，保留ID和哈希防止历史写操作重放。"""
        self.repository.expire_results(cutoff)
