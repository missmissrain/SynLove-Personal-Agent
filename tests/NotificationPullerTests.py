"""功能：验证通道服务持久接收后台通知。
实现：临时实例目录和假的远端接口。注册参数：无，不连接外部服务。
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from channels.NotificationPuller import NotificationPuller


class NotificationPullerTests(unittest.TestCase):
    """验证先持久入队再确认，以及停止条件。"""

    def test_uses_instance_inbox_before_acknowledging(self):
        """无参数；远端确认前必须收到QQ持久出站回执，稳定通知ID作为幂等键。"""
        ident = "b" * 64
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "config/channelTargets.json"
            config.parent.mkdir(parents=True)
            config.write_text('{"qq":{"userOpenid":"fake-user"}}', encoding="utf-8")
            home = root / "personal"
            store = Mock()
            store.pending.side_effect = [[{"id": ident, "text": "测试"}], []]

            with patch("channels.NotificationPuller.ConnectorProcess.for_root") as connector:
                connector.return_value.call.return_value = {"ok": True, "value": {"id": "durable-receipt"}}
                def acknowledge(value):
                    """value为通知ID；确认之前协议入队已经返回完整持久回执。"""
                    self.assertEqual(value, ident)
                    call = connector.return_value.call.call_args
                    self.assertEqual(call.args[0], "qq.enqueue")
                    self.assertEqual(call.args[1], {"reply": {"text": "测试", "target": {"userOpenid": "fake-user"},
                                                            "dedupeKey": "backend-" + ident}})
                store.acknowledge.side_effect = acknowledge
                with patch.dict(os.environ, {"DSH_HOME": str(home)}), \
                     patch("channels.NotificationPuller.NotificationClient", return_value=store):
                    self.assertEqual(NotificationPuller(root).pull_results(), {"accepted": 1, "errors": []})
                self.assertFalse((home / "backendNotifications").exists())

    def test_stopped_receiver_does_not_poll(self):
        """无参数；停止信号存在时不登记或连接远端。"""
        closed = Event()
        closed.set()
        with patch("channels.NotificationPuller.NotificationClient") as registry:
            NotificationPuller(".").run_background(closed)
            registry.assert_not_called()
