"""功能：核对既有记事簿数据由 memory 插件经公共动作读写。
实现：用临时项目根和历史 JSONL 文件验证迁移前后数据、提醒水位及标记。
注册参数：无；不连接生产服务或访问真实记事簿。
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pluginService.plugins.memory.Plugin import Plugin


class NotebookOwnershipTests(unittest.TestCase):
    """确认插件是既有数据的唯一文件写入方。"""

    def test_legacy_entries_and_nudge_state_round_trip(self):
        """无参数；旧条目可查询，新条目及已播状态经插件保存并在重建实例后可读。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "runtime/dsh/notebook"
            path.mkdir(parents=True)
            old = {"id": "note-old", "topic_id": "inference-travel", "kind": "inference",
                   "title": "旅行", "summary": "旧结果", "sources": [],
                   "created_at": 1000, "fresh_hours": 72}
            (path / "entries.jsonl").write_text(json.dumps(old, ensure_ascii=False) + "\n", encoding="utf-8")
            config = root / "serviceConfig.json"
            config.write_text(json.dumps({"version": 1, "services": {"plugins": {
                "baseURL": "http://127.0.0.1:8830", "management": "external",
                "timelineDir": "runtime/timeline", "graphDir": "runtime/graph",
                "notebookDir": "runtime/dsh/notebook"}}}), encoding="utf-8")
            with patch.dict(os.environ, {"SYNLOVE_SERVICE_CONFIG": str(config)}):
                plugin = Plugin(root)
                def call(operation, params=None):
                    """operation/params 为记事簿动作及参数；通过插件统一入口读取结构化回执。"""
                    return plugin.handle("notebook_call", {"operation": operation,
                                                            "params": params or {}})["structuredContent"]
                self.assertEqual(call("notebook_get", {"id": "note-old"})["entry"]["summary"], "旧结果")
                entry = call("notebook_append", {"title": "新结果", "summary": "已查到",
                                                 "topic_id": "inference-travel", "kind": "inference",
                                                 "sources": [], "fresh_hours": 72,
                                                 "created_at": 2000})["entry"]
                call("notebook_mark_mentioned", {"ids": [entry["id"]], "now": 3000})
                self.assertEqual(call("notebook_get", {"id": entry["id"]})["entry"]["mentioned_at"], 3000)
                self.assertGreater(call("notebook_state")["next_nudge_at"], 2000)
                restored = Plugin(root)
                reply = restored.handle("notebook_call", {"operation": "notebook_entries", "params": {}})
                self.assertEqual(len(reply["structuredContent"]["entries"]), 2)


if __name__ == "__main__":
    unittest.main()
