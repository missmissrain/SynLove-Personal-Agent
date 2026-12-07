"""功能：事实服务拥有的通知投递状态仓储，保留旧通知库格式与幂等键。
实现：全部SQL经SqlDatabase事务；同ID不同正文拒绝，确认后保留收据防止重放。
注册参数：path为所属通知库路径；不自行查找其他服务的文件。
"""

import hashlib
import time

from kernel.storage.Repository import Repository
from kernel.storage.SqlDatabase import SqlDatabase


class NotificationRepository(Repository):
    """持久保存待接收通知及接收确认，确认不等于平台实际送达。"""

    def __init__(self, path):
        """path为Facts配置指定的所属数据库；兼容旧id/text/created/acked表。"""
        super().__init__(SqlDatabase(path, timeout=10))
        self.database.migrate(['CREATE TABLE IF NOT EXISTS notifications '
                               '(id TEXT PRIMARY KEY,text TEXT NOT NULL,created REAL NOT NULL,acked REAL)'])

    def enqueue(self, text, key):
        """text为1至30000字正文，key为非空业务稳定ID；返回兼容旧协议的SHA256通知ID。"""
        if not isinstance(text, str) or not text.strip() or len(text) > 30000:
            raise ValueError('通知正文无效')
        if not isinstance(key, str) or not key.strip() or len(key) > 4096:
            raise ValueError('通知稳定ID无效')
        ident = hashlib.sha256(key.encode()).hexdigest()
        with self.database.session() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT text FROM notifications WHERE id=?', (ident,)).fetchone()
            if row and row[0] != text:
                raise ValueError('同一通知ID已有不同正文')
            db.execute('INSERT OR IGNORE INTO notifications VALUES(?,?,?,NULL)', (ident, text, time.time()))
        return ident

    def pending(self):
        """无参数；按旧顺序返回最早20条未接收确认的通知，不因离线或重启丢弃。"""
        return self.query('SELECT id,text,created FROM notifications WHERE acked IS NULL ORDER BY created,id LIMIT 20')

    def acknowledge(self, ident):
        """ident为已经持久接收的通知ID；重复确认不改变首次确认时间，不删除收据。"""
        if self.execute('UPDATE notifications SET acked=COALESCE(acked,?) WHERE id=?',
                        (time.time(), ident)) != 1:
            raise ValueError('通知不存在')
