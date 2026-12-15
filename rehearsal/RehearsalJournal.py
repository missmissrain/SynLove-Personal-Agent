"""预演日志：把每轮预演写进时间线（不新建数据库，也不打扰主人）。

参数 root 为个人实例仓库根目录；config 提供预演配置，记忆写入通过服务MCP。

注册参数：
- 时间线与索引由记忆服务拥有；调用方不打开或修改所属文件。
- 去重：runtime/rehearsal-state.json 里 apps[<名字>].journaled 记录已记账的 delivery。
"""
import hashlib
import json
import time
from pathlib import Path

from kernel.storage.AtomicJson import AtomicJson

from services.CoreTaskClient import CoreTaskClient
from pluginService.client.MemoryClient import MemoryClient


class RehearsalJournal:
    """把已结束的预演任务写成时间线条目，并顺带记录产出的 skill。"""

    role = "rehearsal"

    def __init__(self, root, config):
        """root为仓库根目录，config为预演配置字典。"""
        self.root = Path(root)
        self.config = config or {}
        self.tasks = CoreTaskClient(self.root)
        self.state_path = self.root / str(self.config.get("stateFile") or "runtime/rehearsal-state.json")
        self.skill_root = self.root / str(self.config.get("skillRoot") or "runtime/dsh/rehearsalSkills")

    def state(self):
        """无参数；读取预演状态。"""
        if not self.state_path.is_file():
            return {}
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8-sig"))
        except Exception:
            return {}

    def save_state(self, state):
        """state为状态字典；原子写入。"""
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        AtomicJson.write(self.state_path, state)

    def find_task(self, delivery):
        """delivery为注入编号；返回 (task_id, state) 或 None。"""
        if not delivery:
            return None
        return self.tasks.find_by_origin(delivery)

    def steps(self, task_id):
        """task_id为任务；返回进度条数。"""
        return self.tasks.progress_count(task_id)

    def skills_since(self, since_ts):
        """since_ts为秒级时间；返回此后更新过的预演 skill 目录名。"""
        if not self.skill_root.is_dir():
            return []
        out = []
        for path in self.skill_root.iterdir():
            if not path.is_dir():
                continue
            skill = path / "SKILL.md"
            try:
                if skill.is_file() and skill.stat().st_mtime >= since_ts:
                    out.append(path.name)
            except OSError:
                continue
        return sorted(out)

    def append_timeline(self, text, ts_ms, entry_id=None):
        """text 为正文，ts_ms 为所属日期的时间，entry_id 为可跨重试复用的记录编号。"""
        entry = {"id": entry_id or "rehearsal:%d" % ts_ms, "ts": ts_ms, "role": self.role, "text": text,
                 "kind": "rehearsal", "user_id": "rehearsal@local", "session_id": "rehearsal"}
        return MemoryClient(root=self.root).call("memory_append", {"entry": entry})["written"]

    def journal_pending(self):
        """无参数；把已结束但未记账的预演写进时间线，返回新增文本列表。"""
        state = self.state()
        apps = state.get("apps") or {}
        written = []
        changed = False
        for name, entry in list(apps.items()):
            delivery = entry.get("delivery")
            if not delivery or delivery in (entry.get("journaled") or []):
                continue
            found = self.find_task(delivery)
            if found is None:
                continue
            task_id, task_state = found
            if task_state not in ("succeeded", "partial", "failed", "cancelled", "interrupted"):
                continue
            since = float(entry.get("at") or 0)
            skills = self.skills_since(since) if since else []
            text = "[预演] %s（%s）→ %s（%d 步）· %s" % (
                name, entry.get("device") or "?", task_state, self.steps(task_id),
                ("产出 " + "、".join(skills)) if skills else "本轮没有产出 skill")
            # 记忆服务按日期和 ID 去重。两者在首次写入前确定，索引写入失败后仍可重试。
            key = json.dumps([delivery, name], ensure_ascii=False).encode("utf-8")
            entry_id = "rehearsal:" + hashlib.sha256(key).hexdigest()
            pending = entry.get("journalPending") or {}
            if pending.get("id") != entry_id:
                pending = {"id": entry_id, "ts": int(time.time() * 1000)}
                entry["journalPending"] = pending
                self.save_state(state)
            if self.append_timeline(text, pending["ts"], entry_id):
                written.append(text)
            entry["journaled"] = list(entry.get("journaled") or []) + [delivery]
            entry["last_outcome"] = task_state
            entry.pop("journalPending", None)
            apps[name] = entry
            changed = True
        if changed:
            state["apps"] = apps
            self.save_state(state)
        return written
