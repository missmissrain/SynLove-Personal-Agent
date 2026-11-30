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
            lookup = Mock(side_effect=[{"management": "external"}, {"management": "managed"}])

            def request(method, path, body=None):
                """method/path/body 为远端请求；确认时检查落盘顺序。"""
                if method == "GET":
                    return json.dumps({"items": [{"id": ident, "text": "测试"}]}).encode()
                self.assertEqual((path, body), (f"/notifications/{ident}/ack", b"{}"))
                saved = json.loads((home / "backendNotifications" / (ident + ".json")).read_text(encoding="utf-8"))
                self.assertEqual(saved, {"id": ident, "text": "测试", "target": {"userOpenid": "fake-user"}})
                return b"{}"

            with patch.dict(os.environ, {"DSH_HOME": str(home)}), \
                 patch("channels.NotificationPuller.ServiceRegistry", return_value=Mock(get_service=lookup)), \
                 patch("channels.NotificationPuller.ServiceTransport", return_value=Mock(request=request)):
                self.assertEqual(NotificationPuller(root).pull_results(), {"accepted": 1, "errors": []})

    def test_stopped_receiver_does_not_poll(self):
        """无参数；停止信号存在时不登记或连接远端。"""
        closed = Event()
        closed.set()
        with patch("channels.NotificationPuller.ServiceRegistry") as registry:
            NotificationPuller(".").run_background(closed)
            registry.assert_not_called()
