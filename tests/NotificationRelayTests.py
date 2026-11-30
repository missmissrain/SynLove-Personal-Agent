"""功能：通知统一出口的四态回执测试——终端、QQ、更新三条路径。

注册参数：无；全部使用桩对象，不访问网络、不接触真实终端。
"""

import unittest
from pathlib import Path

from channels.NotificationRelay import NotificationRelay


class _Terminal:
    """可编排返回值的终端网关桩。"""

    def __init__(self, reply=None, error=None):
        self.reply = reply if reply is not None else {"ok": True}
        self.error = error
        self.calls = []

    def dispatch(self, device, kind, params=None):
        self.calls.append((device, kind, params))
        if self.error:
            raise self.error
        return self.reply


class NotificationRelayTests(unittest.TestCase):
    """回执必须统一为 queued/delivered/pending/failed。"""

    def test_terminal_delivered(self):
        terminal = _Terminal({"ok": True, "delivered": True})
        relay = NotificationRelay(".", terminal=terminal)
        receipt = relay.send("terminal", "phone", "你好")
        self.assertEqual(receipt["state"], "delivered")
        device, kind, params = terminal.calls[0]
        self.assertEqual((device, kind), ("phone", "notices"))
        self.assertEqual(params["text"], "你好")

    def test_terminal_pending(self):
        relay = NotificationRelay(".", terminal=_Terminal({"ok": True, "pending": True}))
        self.assertEqual(relay.send("terminal", "phone", "你好")["state"], "pending")

    def test_terminal_failure(self):
        relay = NotificationRelay(".", terminal=_Terminal(error=OSError("refused")))
        receipt = relay.send("terminal", "phone", "你好")
        self.assertFalse(receipt["ok"])
        self.assertEqual(receipt["state"], "failed")

    def test_qq_queued(self):
        sent = []
        relay = NotificationRelay(".", qq_sender=lambda target, body: sent.append(target) or True)
        receipt = relay.send("qq", "user-1", "提醒")
        self.assertEqual(receipt["state"], "queued")
        self.assertEqual(sent, ["user-1"])

    def test_qq_without_sender_is_explicit_failure(self):
        relay = NotificationRelay(".")
        receipt = relay.send("qq", "user-1", "提醒")
        self.assertEqual(receipt["state"], "failed")
        self.assertIn("未配置", receipt["detail"])

    def test_update_is_pending(self):
        relay = NotificationRelay(".")
        self.assertEqual(relay.send("update", "phone", "新版本已就绪")["state"], "pending")

    def test_empty_text_rejected(self):
        relay = NotificationRelay(".")
        self.assertEqual(relay.send("terminal", "phone", "  ")["state"], "failed")

    def test_unknown_channel_rejected(self):
        relay = NotificationRelay(".")
        self.assertEqual(relay.send("weibo", "x", "y")["state"], "failed")


if __name__ == "__main__":
    unittest.main()
