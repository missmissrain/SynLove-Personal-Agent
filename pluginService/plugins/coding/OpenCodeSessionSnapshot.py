"""功能：读取 OpenCode 本机会话完成候选及最后一轮文本。
实现：经公共只读 SQL 入口查询 OpenCode 自有库；只返回投递所需的固定字段。
注册参数：data_dir 为 OpenCode 数据目录，默认 OPENCODE_DATA_DIR 或用户目录下的 .local/share/opencode。
"""
import json
import os
from pathlib import Path

from kernel.storage.SqlDatabase import SqlDatabase


class OpenCodeSessionSnapshot:
    """OpenCode 会话库的只读快照投影。"""

    def __init__(self, data_dir=None):
        """data_dir 为 OpenCode 自有数据根；默认沿用其环境配置。"""
        self.home = Path(data_dir or os.environ.get("OPENCODE_DATA_DIR")
                         or Path.home() / ".local/share/opencode").resolve()

    def sessions(self, limit=8):
        """limit 为最多会话数；读取 OpenCode 所有者数据库的只读会话目录。"""
        path = self.home / "opencode.db"
        if not path.is_file():
            return []
        with SqlDatabase(path, read_only=True, row_factory=SqlDatabase.NAMED_ROW).snapshot() as db:
            rows = db.execute("SELECT id, directory, title, time_updated FROM session "
                              "WHERE time_archived IS NULL ORDER BY time_updated DESC LIMIT ?",
                              (max(1, min(int(limit), 30)),)).fetchall()
        return [{"tool": "opencode", "id": str(row["id"]),
                 "title": str(row["title"] or "(无标题)"), "workspace": str(row["directory"] or ""),
                 "status": "opencode 会话", "updated_at": int(row["time_updated"] or 0)} for row in rows]

    def messages(self, session_id, limit=12):
        """session_id 为完整或前缀会话 ID；limit 为消息数；返回匹配会话及可读文本。"""
        hits = [item for item in self.sessions(30) if item["id"] == session_id or item["id"].startswith(session_id)]
        if len(hits) != 1 or not session_id:
            return None
        path = self.home / "opencode.db"
        scan = min(400, max(int(limit) * 8, 40))
        out = []
        with SqlDatabase(path, read_only=True, row_factory=SqlDatabase.NAMED_ROW).snapshot() as db:
            rows = db.execute("SELECT id, data FROM message WHERE session_id = ? "
                              "ORDER BY rowid DESC LIMIT ?", (hits[0]["id"], scan)).fetchall()
            for row in reversed(rows):
                try:
                    role = json.loads(row["data"]).get("role")
                except (ValueError, TypeError):
                    continue
                if role not in ("user", "assistant"):
                    continue
                parts = db.execute("SELECT data FROM part WHERE message_id = ? ORDER BY rowid ASC",
                                   (row["id"],)).fetchall()
                body = self._text(parts, 6000)
                if body:
                    out.append({"role": role, "text": body})
        return {"session": hits[0], "messages": out[-max(1, min(int(limit), 30)): ]}

    def recent(self, limit=10, summary_limit=1800):
        """limit/summary_limit 为会话数和文本上限；返回最新会话的稳定完成指纹与文本。"""
        path = self.home / "opencode.db"
        if not path.is_file():
            return []
        size = max(1, min(int(limit), 30))
        maximum = max(100, min(int(summary_limit), 8000))
        database = SqlDatabase(path, read_only=True, row_factory=SqlDatabase.NAMED_ROW)
        with database.snapshot() as db:
            sessions = db.execute("SELECT id, directory, title, time_created, time_updated "
                                  "FROM session WHERE time_archived IS NULL "
                                  "ORDER BY time_updated DESC LIMIT ?", (size,)).fetchall()
            items = []
            for session in sessions:
                ident = str(session["id"])
                message = db.execute("SELECT id FROM message WHERE session_id = ? "
                                     "AND data LIKE '%\"role\":\"assistant\"%' "
                                     "ORDER BY rowid DESC LIMIT 1", (ident,)).fetchone()
                if message is None:
                    continue
                parts = db.execute("SELECT data FROM part WHERE message_id = ? ORDER BY rowid ASC",
                                   (message["id"],)).fetchall()
                text = self._text(parts, maximum)
                if not text:
                    continue
                user_parts = db.execute("SELECT p.data FROM part p JOIN message m ON p.message_id = m.id "
                                        "WHERE p.session_id = ? AND m.data LIKE '%\"role\":\"user\"%' "
                                        "ORDER BY p.rowid DESC LIMIT 20", (ident,)).fetchall()
                task = self._text(user_parts, maximum, first=True)
                items.append({"id": ident, "workspace": str(session["directory"] or ""),
                              "title": str(session["title"] or ""),
                              "created_at": int(session["time_created"] or 0),
                              "updated_at": int(session["time_updated"] or 0),
                              "message_id": str(message["id"]), "text": text,
                              "task": task})
        return items

    @staticmethod
    def _text(rows, maximum, first=False):
        """rows 为 part JSON 行；maximum 为字符上限；first 控制只取最后一条用户文本。"""
        texts = []
        for row in rows:
            try:
                part = json.loads(row["data"])
            except (ValueError, TypeError):
                continue
            if part.get("type") == "text" and isinstance(part.get("text"), str) and part["text"].strip():
                texts.append(part["text"].strip())
                if first or len("\n".join(texts)) >= maximum:
                    break
        return "\n".join(texts)[:maximum]
