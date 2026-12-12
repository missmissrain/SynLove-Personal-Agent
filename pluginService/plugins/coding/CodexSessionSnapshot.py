"""功能：读取 Codex 本机会话完成状态，供编码插件发布只读快照。
实现：经统一只读 SQL 入口查询线程，限制 rollout 在 Codex 会话目录内，只读取尾部日志。
注册参数：home 为 Codex 资料目录，默认 CODEX_HOME 或用户目录下的 .codex。
"""
import json
import os
from pathlib import Path

from kernel.storage.SqlDatabase import SqlDatabase


class CodexSessionSnapshot:
    """Codex 会话数据库与 rollout 的只读投影。"""

    def __init__(self, home=None):
        """home 为 Codex 自有目录；默认遵循 CLI 的 CODEX_HOME。"""
        self.home = Path(home or os.environ.get("CODEX_HOME") or Path.home() / ".codex").resolve()

    def recent(self, limit=8, summary_limit=1800):
        """limit/summary_limit 为最大会话数和摘要字数；返回最近线程状态与最终答复。"""
        path = self.home / "state_5.sqlite"
        if not path.is_file():
            return []
        size = max(1, min(int(limit), 30))
        maximum = max(100, min(int(summary_limit), 8000))
        with SqlDatabase(path, read_only=True, row_factory=SqlDatabase.NAMED_ROW).snapshot() as db:
            rows = db.execute("SELECT id, rollout_path, cwd, title FROM threads "
                              "WHERE archived = 0 ORDER BY updated_at DESC LIMIT ?", (size,)).fetchall()
        items = []
        for row in rows:
            rollout = Path(str(row["rollout_path"] or ""))
            lines = self._tail(rollout)
            status, at = "等待首次运行", None
            title = str(row["title"] or "未命名任务")
            answer = ""
            for line in lines:
                try:
                    event = json.loads(line)
                except (ValueError, TypeError):
                    continue
                payload = event.get("payload") or {}
                if event.get("type") == "event_msg":
                    kind = payload.get("type")
                    if kind == "user_message" and isinstance(payload.get("message"), str):
                        text = self._clean_title(payload["message"])
                        if text:
                            title = text
                    if kind in ("task_started", "task_complete", "turn_aborted"):
                        status = {"task_started": "运行中", "task_complete": "已完成",
                                  "turn_aborted": "已中止"}[kind]
                        at = event.get("timestamp")
                if event.get("type") == "response_item" and payload.get("type") == "message" \
                        and payload.get("role") == "assistant":
                    parts = payload.get("content") or []
                    text = "\n".join(str(part.get("text") or part.get("output_text") or "")
                                     for part in parts if isinstance(part, dict)).strip()
                    if text:
                        answer = text
            items.append({"thread_id": str(row["id"]), "workspace": str(row["cwd"] or ""),
                          "title": title[:500], "status": status, "event_at": at,
                          "summary": answer[:maximum]})
        return items

    def sessions(self, limit=8):
        """limit 为最多会话数；返回供桥接工具展示的只读会话目录。"""
        path = self.home / "state_5.sqlite"
        if not path.is_file():
            return []
        with SqlDatabase(path, read_only=True, row_factory=SqlDatabase.NAMED_ROW).snapshot() as db:
            rows = db.execute("SELECT id, rollout_path, cwd, title, updated_at FROM threads "
                              "WHERE archived = 0 ORDER BY updated_at DESC LIMIT ?",
                              (max(1, min(int(limit), 30)),)).fetchall()
        items = []
        for row in rows:
            messages = self._messages(Path(str(row["rollout_path"] or "")), 12)
            title = next((item["text"] for item in reversed(messages) if item["role"] == "user"), None)
            items.append({"tool": "codex", "id": str(row["id"]),
                          "title": (title or str(row["title"] or "未命名任务"))[:80],
                          "workspace": str(row["cwd"] or "").removeprefix("\\\\?\\"),
                          "status": self._status(Path(str(row["rollout_path"] or ""))),
                          "updated_at": int(row["updated_at"] or 0)})
        return items

    def messages(self, session_id, limit=12):
        """session_id 为完整或前缀会话 ID；limit 为消息数；返回匹配会话及消息。"""
        hits = [item for item in self.sessions(30) if item["id"] == session_id or item["id"].startswith(session_id)]
        if len(hits) != 1 or not session_id:
            return None
        path = self.home / "state_5.sqlite"
        with SqlDatabase(path, read_only=True, row_factory=SqlDatabase.NAMED_ROW).snapshot() as db:
            row = db.execute("SELECT rollout_path FROM threads WHERE id = ?", (hits[0]["id"],)).fetchone()
        return {"session": hits[0], "messages": self._messages(Path(str(row["rollout_path"] or "")), limit)}

    def _messages(self, rollout, limit):
        """rollout 为会话日志路径；limit 为最多条数；只读取用户与助手文本。"""
        out = []
        for line in self._tail(rollout):
            try:
                event = json.loads(line)
            except (ValueError, TypeError):
                continue
            payload = event.get("payload") or {}
            if event.get("type") != "response_item" or payload.get("type") != "message":
                continue
            role = payload.get("role")
            if role not in ("user", "assistant"):
                continue
            body = "\n".join(str(part.get("text") or part.get("output_text") or "")
                             for part in payload.get("content") or [] if isinstance(part, dict)).strip()
            if role == "user":
                body = self._clean_title(body)
            if body:
                out.append({"role": role, "text": body, "at": event.get("timestamp")})
        return out[-max(1, min(int(limit), 30)):]

    def _status(self, rollout):
        """rollout 为会话日志路径；返回最后一个生命周期事件的状态。"""
        status = "未知"
        for line in self._tail(rollout):
            try:
                event = json.loads(line)
            except (ValueError, TypeError):
                continue
            kind = (event.get("payload") or {}).get("type") if event.get("type") == "event_msg" else ""
            status = {"task_started": "运行中", "task_complete": "已完成", "turn_aborted": "已中止"}.get(kind, status)
        return status

    def _tail(self, rollout):
        """rollout 为数据库登记的 JSONL 路径；只读取 Codex 会话根内最后四 MiB。"""
        base = (self.home / "sessions").resolve()
        if not rollout.is_file() or not rollout.resolve().is_relative_to(base):
            return []
        with rollout.open("rb") as source:
            source.seek(max(0, rollout.stat().st_size - 4 * 1024 * 1024))
            return source.read().decode("utf-8", "replace").splitlines()

    @staticmethod
    def _clean_title(message):
        """message 为原始用户消息；移除 Codex 包装并排除环境上下文。"""
        marker = "## My request for Codex:"
        text = message[message.index(marker) + len(marker):] if marker in message else message
        text = text.strip()
        if text.startswith(("<environment_context>", "<permissions instructions>")):
            return ""
        return text
