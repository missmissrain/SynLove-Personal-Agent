"""功能：仅记录文件名、源机器和目标机器，不保存正文、分块、Base64或完整路径。

注册参数path为私有SQLite记录库；仅在成功提交文件后登记一行。
"""
from kernel.storage.SqlDatabase import SqlDatabase
from pathlib import PureWindowsPath


class TransferHistory:
    """传输历史与短期命令去重状态分开，历史表严格只有三个业务字段。"""

    def __init__(self, path):
        """path指定已存在父目录中的历史库，不额外复制文件正文。"""
        self.path = str(path)

    def record_transfer(self, path, source, target):
        """path仅取文件名；source/target为已解析设备ID，记录一次已验证完成的搬运。"""
        name = PureWindowsPath(path).name
        database = SqlDatabase(self.path, timeout=5)
        database.migrate(["CREATE TABLE IF NOT EXISTS transfers(fileName TEXT,source TEXT,target TEXT)"])
        with database.session() as db:
            db.execute("INSERT INTO transfers(fileName,source,target) VALUES(?,?,?)", (name, source, target))
