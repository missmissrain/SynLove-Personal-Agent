"""功能：验证Facts QQ入站持久化、重放去重、账号隔离和消费确认。
实现：真实临时SQLite及并发连接，不连接消息平台，不以进程内列表替代存储。
注册参数：无，统一测试阶段运行。
"""
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from facts.qq.QqRepository import QqRepository


class QqIngressRepositoryTests(unittest.TestCase):
    """通道接收和Core消费分离；重建仓储或Core离线不能丢掉已接收事件。"""

    def test_reopen_dedupe_confirm_and_account_isolation(self):
        """相同消息只入队一次，其他账号独立；确认清正文且平台重放不复活已完成记录。"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "facts-qq.db"
            event = {"t": "C2C_MESSAGE_CREATE", "d": {"id": "platform-one", "content": "临时测试消息"}}
            first = QqRepository(path).ingress.accept({"account": "a", "event": event})
            store = QqRepository(path).ingress
            repeated = store.accept({"account": "a", "event": event})
            self.assertEqual(first, repeated)
            other = store.accept({"account": "b", "event": event})
            self.assertNotEqual(first["id"], other["id"])
            self.assertEqual(store.pending({"account": "a"})["events"], [{"id": first["id"], "event": event}])
            with self.assertRaises(ValueError):
                store.acknowledge({"account": "b", "id": first["id"]})
            self.assertTrue(store.acknowledge({"account": "a", "id": first["id"]})["acknowledged"])
            self.assertEqual(store.pending({"account": "a"})["events"], [])
            self.assertTrue(store.accept({"account": "a", "event": event})["acknowledged"])
            with QqRepository(path).database.session() as db:
                body = db.execute("SELECT event_json FROM qq_ingress WHERE id=?", (first["id"],)).fetchone()[0]
            self.assertEqual(body, "{}")
            self.assertEqual(len(store.pending({"account": "b"})["events"]), 1)

    def test_concurrent_platform_replay_creates_one_record(self):
        """多个通道请求并发提交同一平台ID时，SQLite唯一约束返回同一入站序号。"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "facts-qq.db"
            event = {"t": "GROUP_AT_MESSAGE_CREATE", "d": {"id": "same-message", "content": "fixture"}}

            def accept(_index):
                """_index为并发任务号；每个任务使用独立正式数据库连接。"""
                return QqRepository(path).ingress.accept({"account": "fixture", "event": event})["id"]

            with ThreadPoolExecutor(max_workers=4) as pool:
                ids = list(pool.map(accept, range(12)))
            self.assertEqual(len(set(ids)), 1)
            self.assertEqual(len(QqRepository(path).ingress.pending({"account": "fixture"})["events"]), 1)

    def test_invalid_events_do_not_create_messages(self):
        """缺少账号、平台ID或错误事件类型均拒绝，不能伪造空消息让Core确认。"""
        with tempfile.TemporaryDirectory() as folder:
            store = QqRepository(Path(folder) / "facts-qq.db").ingress
            for args in ({"account": "", "event": {}}, {"account": "a", "event": {"t": "READY", "d": {"id": "x"}}},
                         {"account": "a", "event": {"t": "C2C_MESSAGE_CREATE", "d": {}}}):
                with self.assertRaises(ValueError):
                    store.accept(args)
            self.assertEqual(store.pending({"account": "a"})["events"], [])
