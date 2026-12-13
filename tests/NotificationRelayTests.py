"""功能：通知统一出口的四态回执测试——终端、QQ、更新三条路径。

注册参数：无；全部使用桩对象，不访问网络、不接触真实终端。
"""

import unittest
import tempfile
from pathlib import Path
from unittest.mock import Mock

from channels.NotificationRelay import NotificationRelay
from channels.MessageEnvelope import MessageEnvelope
from channels.MessageGateway import MessageGateway
from channels.QqSender import QqSender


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

    def test_nonempty_failure_is_not_queued(self):
        """无参数；旧 QQ 适配返回失败字典不能因非空而误报入队。"""
        relay = NotificationRelay(".", qq_sender=lambda target, body: {"ok": False, "error": "拒绝"})
        value = relay.send("qq", "user", "测试")
        self.assertEqual(value["state"], "failed")
        self.assertEqual(value["detail"], "拒绝")

    def test_envelope_metadata_and_four_states(self):
        """无参数；三通道真实信封经过统一出口，保留回复ID、情绪与目标。"""
        for channel in ("qq", "weixin", "voice"):
            for state in NotificationRelay.STATES:
                sender = Mock(return_value={"ok": state != "failed", "state": state, "id": "receipt"})
                relay = NotificationRelay(".", senders={channel: sender})
                envelope = MessageEnvelope(channel, sender="user", meta={"msgId": "inbound", "emotion": "happy"})
                value = relay.send_envelope(envelope, "文本")
                self.assertEqual(value["state"], state)
                self.assertEqual(value["ok"], state != "failed")
                sender.assert_called_once_with(envelope, "文本")
                self.assertEqual(envelope.meta["msgId"], "inbound")

    def test_unknown_confirmation_and_routed_target(self):
        """无参数；接受但未确认应待确认；语音实际输出目标不能被来源用户覆盖。"""
        relay = NotificationRelay(".", senders={"voice": lambda env, text: {
            "ok": True, "state": "synthesizing", "target": "headphones"}})
        value = relay.send("voice", "phone", "文本")
        self.assertEqual((value["state"], value["target"]), ("pending", "headphones"))
        self.assertEqual(NotificationRelay(".", terminal=_Terminal()).send(
            "terminal", "phone", "文本")["state"], "pending")

    def test_failure_is_not_retried_or_redirected(self):
        """无参数；异常只报告失败，不自动换通道或重复发送。"""
        qq = Mock(side_effect=OSError("断开"))
        voice = Mock()
        relay = NotificationRelay(".", senders={"qq": qq, "voice": voice})
        self.assertEqual(relay.send("qq", "user", "文本")["state"], "failed")
        qq.assert_called_once()
        voice.assert_not_called()

    def test_gateway_inbound_and_outbound_use_relay(self):
        """无参数；真实网关两种入口共用中继，不再直接调发送器。"""
        with tempfile.TemporaryDirectory() as root:
            sender = Mock(return_value={"ok": True, "state": "queued"})
            gateway = MessageGateway(root, senders={"qq": sender}, agent=lambda env: "回答")
            self.assertEqual(gateway.handle_inbound({"channel": "qq", "text": "问"})[
                "dispatch"]["state"], "queued")
            value = gateway.dispatch_text("qq", "user", "主动消息", {"msgId": "msg"})
            self.assertEqual(value["state"], "queued")
            self.assertEqual(sender.call_count, 2)
            self.assertEqual(sender.call_args.args[0].meta["msgId"], "msg")
            self.assertEqual(gateway.status()["last"]["last"]["direction"], "outbound")
            self.assertFalse((Path(root) / "runtime" / "channels" / "gateway.json").exists())

    def test_gateway_failed_outbound_never_returns_success(self):
        """无参数；失败或空正文不能记录成已发送，异常含显式原因。"""
        with tempfile.TemporaryDirectory() as root:
            sender = Mock(return_value={"ok": False, "error": "配额耗尽"})
            gateway = MessageGateway(root, senders={"qq": sender})
            with self.assertRaisesRegex(RuntimeError, "配额耗尽"):
                gateway.dispatch_text("qq", "user", "文本")
            self.assertEqual(gateway.status()["last"], {})
            with self.assertRaisesRegex(RuntimeError, "正文为空"):
                gateway.dispatch_text("qq", "user", " ")
            sender.assert_called_once()

    def test_qq_active_receipt_is_queue_only(self):
        """无参数；Facts 确认持久入队后，QQ 发送器只能返回排队。"""
        with tempfile.TemporaryDirectory() as root:
            config = Path(root) / "config/channelTargets.json"
            config.parent.mkdir()
            config.write_text('{"qq":{"userOpenid":"user"}}', encoding="utf-8")
            store = Mock()
            store.enqueue.return_value = "queued-id"
            sender = QqSender(root=root, notifications=store)
            value = sender(MessageEnvelope("qq", sender="user"), "文本")
            self.assertEqual(value["state"], "queued")
            store.enqueue.assert_called_once()

    def test_qq_passive_unknown_receipt_remains_pending(self):
        """无参数；统一协议没有消息ID时保持待确认，不能伪报送达。"""
        from unittest.mock import patch
        with patch("channels.QqSender.ConnectorProcess.for_root") as connector:
            connector.return_value.call.return_value = {"ok": True, "value": {"ok": True}}
            value = QqSender()(MessageEnvelope("qq", meta={"msgId": "msg"}), "文本")
        self.assertEqual(value["state"], "pending")


if __name__ == "__main__":
    unittest.main()
