"""功能：验证编码插件独占读取 Codex/OpenCode 会话数据。
实现：临时 SQLite 与 rollout 夹具核对最终答复、用户任务和完成指纹。
注册参数：无；统一回归阶段由 unittest discover 执行。
"""
import json
import tempfile
import unittest
from pathlib import Path

from kernel.storage.SqlDatabase import SqlDatabase
from pluginService.plugins.coding.CodexSessionSnapshot import CodexSessionSnapshot
from pluginService.plugins.coding.OpenCodeSessionSnapshot import OpenCodeSessionSnapshot


class CodingSessionSnapshotTests(unittest.TestCase):
    """会话数据只读投影按原应用协议返回。"""

    def setUp(self):
        """无参数；创建不接触真实用户资料的临时目录。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)

    def test_codex_rollout_yields_final_answer(self):
        """无参数；生命周期、用户任务和助手最终答复均由插件读取。"""
        sessions = self.home / "sessions"
        sessions.mkdir()
        rollout = sessions / "rollout.jsonl"
        events = [
            {"type": "event_msg", "timestamp": "2026-12-12T00:00:00Z",
             "payload": {"type": "user_message", "message": "检查项目"}},
            {"type": "event_msg", "timestamp": "2026-12-12T00:01:00Z",
             "payload": {"type": "task_complete"}},
            {"type": "response_item", "payload": {"type": "message", "role": "assistant",
                                                 "content": [{"type": "output_text", "text": "检查完成"}]}},
        ]
        rollout.write_text("\n".join(json.dumps(row, ensure_ascii=False, separators=(",", ":"))
                                     for row in events), encoding="utf-8")
        db = SqlDatabase(self.home / "state_5.sqlite")
        with db.session() as conn:
            conn.execute("CREATE TABLE threads (id TEXT, rollout_path TEXT, cwd TEXT, title TEXT, "
                         "updated_at INTEGER, archived INTEGER)")
            conn.execute("INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?)",
                         ("thread-1", str(rollout), "G:/project", "旧标题", 1, 0))
        item = CodexSessionSnapshot(self.home).recent()[0]
        self.assertEqual((item["title"], item["status"], item["summary"]),
                         ("检查项目", "已完成", "检查完成"))

    def test_opencode_last_assistant_message_is_fingerprint(self):
        """无参数；最后助手消息 ID 与对应文本构成稳定去重指纹。"""
        db = SqlDatabase(self.home / "opencode.db")
        with db.session() as conn:
            conn.execute("CREATE TABLE session (id TEXT, directory TEXT, title TEXT, time_created INTEGER, "
                         "time_updated INTEGER, time_archived INTEGER)")
            conn.execute("CREATE TABLE message (id TEXT, session_id TEXT, data TEXT)")
            conn.execute("CREATE TABLE part (message_id TEXT, session_id TEXT, data TEXT)")
            conn.execute("INSERT INTO session VALUES ('s1', 'G:/project', '任务', 1000, 2000, NULL)")
            conn.execute("INSERT INTO message VALUES ('m1', 's1', ?)", ('{"role":"assistant"}',))
            conn.execute("INSERT INTO message VALUES ('u1', 's1', ?)", ('{"role":"user"}',))
            conn.execute("INSERT INTO part VALUES ('m1', 's1', ?)", ('{"type":"text","text":"完成"}',))
            conn.execute("INSERT INTO part VALUES ('u1', 's1', ?)", ('{"type":"text","text":"处理任务"}',))
        item = OpenCodeSessionSnapshot(self.home).recent()[0]
        self.assertEqual((item["message_id"], item["text"], item["task"]),
                         ("m1", "完成", "处理任务"))
