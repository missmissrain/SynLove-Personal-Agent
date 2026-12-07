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
    """验证先落盘再确认，以及停止条件。"""

    def test_uses_instance_inbox_before_acknowledging(self):
        """无参数；远端确认时收件箱文件必须已可读，通知 ID 原样保留。"""
        ident = "b" * 64
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "newsDigest/config/newsDigest.json"
            config.parent.mkdir(parents=True)
            config.write_text('{"push":{"userOpenid":"fake-user"}}', encoding="utf-8")
            home = root / "personal"
            store = Mock()
            store.pending.side_effect = [[{"id": ident, "text": "测试"}], []]

            def acknowledge(value):
                """value为Facts通知ID；确认时检查完整收件箱已经持久接收。"""
                self.assertEqual(value, ident)
                saved = json.loads((home / "backendNotifications" / (ident + ".json")).read_text(encoding="utf-8"))
                self.assertEqual(saved, {"id": ident, "text": "测试", "target": {"userOpenid": "fake-user"}})
            store.acknowledge.side_effect = acknowledge

            with patch.dict(os.environ, {"DSH_HOME": str(home)}), \
                 patch("channels.NotificationPuller.NotificationClient", return_value=store):
                self.assertEqual(NotificationPuller(root).pull_results(), {"accepted": 1, "errors": []})

    def test_stopped_receiver_does_not_poll(self):
        """无参数；停止信号存在时不登记或连接远端。"""
        closed = Event()
        closed.set()
        with patch("channels.NotificationPuller.NotificationClient") as registry:
            NotificationPuller(".").run_background(closed)
            registry.assert_not_called()
