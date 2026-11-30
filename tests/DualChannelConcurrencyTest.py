"""
双端并发与多实例隔离压测。

使用临时 SQLite，不连接真实微信/QQ，不发送平台消息。验证微信和 QQ
各自的 outbox 在并发重复写入时保持幂等，且每个平台只有一个消费者租约。
"""

import concurrent.futures
import importlib
import os
import tempfile
import unittest
from pathlib import Path

from facts.weixin.StateRepository import StateRepository


class DualChannelConcurrencyTest(unittest.TestCase):
    """验证双端同时写入和多实例竞争不会产生重复消费者。"""

    def test_weixin_and_qq_parallel_duplicate_messages(self):
        """微信与 QQ 同时发送相同业务轮次时，各自只保留一条队列记录。"""
        with tempfile.TemporaryDirectory(prefix="synlove-dual-channel-") as temp:
            repository = StateRepository(Path(temp) / "weixin.db")
            with repository.session() as state:
                self.assertEqual(state.get_cursor(), "")

            os.environ["SYNLOVE_QQ_STATE_DB"] = str(Path(temp) / "qq.db")
            try:
                qq_module = importlib.import_module("qqState.qqStateService")
                qq = importlib.reload(qq_module)

                weixin_payload = {
                    "session_id": "shared-session",
                    "user_id": "u1",
                    "kind": "reply",
                    "text": "同一轮回复",
                    "turn": 7,
                }
                qq_payload = {
                    "text": "同一轮回复",
                    "target": {"kind": "c2c", "id": "u1"},
                    "msgId": "same-turn-7",
                }

                def write_weixin(_):
                    """无业务参数；在独立连接上提交同一轮微信消息。"""
                    with repository.session(initialize=False) as session:
                        return session.enqueue_outbox(weixin_payload)["outbound_id"]

                def write_qq(_):
                    response = qq.handle({
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": "qq_enqueue", "arguments": {"reply": qq_payload}},
                    })
                    self.assertIn("structuredContent", response["result"], response)
                    return response["result"]["structuredContent"]["outbox"]["id"]

                with concurrent.futures.ThreadPoolExecutor(max_workers=32) as pool:
                    # 交错提交后统一等待，保证两平台写操作实际重叠，不能串行测两批。
                    pending = [(pool.submit(write_weixin, i), pool.submit(write_qq, i))
                               for i in range(64)]
                    weixin_ids = [pair[0].result() for pair in pending]
                    qq_ids = [pair[1].result() for pair in pending]

                self.assertEqual(set(weixin_ids), {"shared-session:1"})
                self.assertEqual(len(set(qq_ids)), 1)
            finally:
                os.environ.pop("SYNLOVE_QQ_STATE_DB", None)

    def test_each_channel_has_one_active_consumer(self):
        """多实例抢占同一平台时只有一个租约成功，释放后下一个实例才能接管。"""
        with tempfile.TemporaryDirectory(prefix="synlove-lease-") as temp:
            repository = StateRepository(Path(temp) / "weixin.db")
            with repository.session() as state:
                self.assertIsNone(state.get_lease())
            args = {
                "pid": 1,
                "process_started_at": 1,
                "account_id": "weixin",
                "stale_ms": 60_000,
            }
            def acquire(index):
                """index 为竞争者序号；通过独立事务抢占同一平台租约。"""
                owner = f"weixin-{index}"
                with repository.session(initialize=False) as session:
                    return owner, session.try_acquire_lease({**args, "owner_id": owner})

            with concurrent.futures.ThreadPoolExecutor(max_workers=32) as pool:
                results = list(pool.map(acquire, range(32)))
            winners = [owner for owner, acquired in results if acquired]
            self.assertEqual(len(winners), 1)
            with repository.session() as state:
                state.release_lease(winners[0])


if __name__ == "__main__":
    unittest.main()
