"""功能：主动研究卡片、预算、跳过期和强制标记的唯一持久化仓储。
实现：沿用既有 JSON/JSONL 路径和格式，在主动服务内串行读写并原子替换状态文件。
注册参数：root 为项目根；DSH_HOME 可覆盖既有数据根，默认 runtime/dsh。
"""
import json
import os
import threading
from datetime import datetime
from pathlib import Path
from uuid import uuid4


class ProactiveStateRepository:
    """只由主动服务持有的研究状态仓储。"""

    def __init__(self, root):
        """root 为项目根；复用旧版主动研究状态目录。"""
        self.home = Path(os.environ.get("DSH_HOME") or Path(root) / "runtime" / "dsh") / "proactive"
        self.home.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()

    def _read_json(self, name, default):
        """name 为固定文件名；不存在时返回 default，损坏时拒绝覆盖旧数据。"""
        path = self.home / name
        if not path.exists():
            return default
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError) as error:
            raise RuntimeError("主动状态文件不可读取") from error
        if not isinstance(value, type(default)):
            raise RuntimeError("主动状态文件格式无效")
        return value

    def _write_json(self, name, value):
        """name/value 为固定文件和 JSON 值；先写同目录临时文件再原子替换。"""
        path = self.home / name
        temp = path.with_name(path.name + "." + uuid4().hex + ".tmp")
        try:
            temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)

    def state(self):
        """无参数；读取每日预算和播报水位，保留既有字段。"""
        with self.lock:
            raw = self._read_json("state.json", {})
            today = datetime.now().astimezone().strftime("%Y-%m-%d")
            value = {"version": 1, "day": raw.get("day") if isinstance(raw.get("day"), str) else today,
                     "searches": raw.get("searches") if type(raw.get("searches")) is int else 0}
            for key in ("profile_hash", "last_delivery_at", "next_research_at"):
                item = raw.get(key)
                if (isinstance(item, str) if key == "profile_hash" else type(item) in (int, float)):
                    value[key] = item
            return value

    def set_state(self, patch):
        """patch 为已校验的状态增量；合并写入并返回新状态。"""
        if not isinstance(patch, dict) or set(patch) - {"day", "searches", "profile_hash",
                                                     "last_delivery_at", "next_research_at"}:
            raise ValueError("主动状态字段无效")
        if any(type(value) is not str for key, value in patch.items() if key in ("day", "profile_hash")):
            raise ValueError("主动状态文本无效")
        if any(type(value) not in (int, float) or value < 0 for key, value in patch.items()
               if key in ("searches", "last_delivery_at", "next_research_at")):
            raise ValueError("主动状态时间或预算无效")
        with self.lock:
            value = {**self.state(), **patch, "version": 1}
            self._write_json("state.json", value)
            return value

    def cards(self):
        """无参数；逐行读取卡片，忽略单行损坏并保留旧格式。"""
        with self.lock:
            try:
                lines = (self.home / "cards.jsonl").read_text(encoding="utf-8").splitlines()
            except OSError:
                return []
            rows = []
            for line in lines:
                try:
                    card = json.loads(line)
                    if isinstance(card, dict) and isinstance(card.get("id"), str) and isinstance(card.get("text"), str):
                        rows.append(card)
                except ValueError:
                    continue
            return rows

    def _write_cards(self, rows):
        """rows 为完整卡片列表；沿用 JSONL 格式原子替换。"""
        path = self.home / "cards.jsonl"
        temp = path.with_name(path.name + "." + uuid4().hex + ".tmp")
        try:
            temp.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)

    def append_card(self, card):
        """card 为待播卡片；验证必要字段并保留最近 200 至 300 条。"""
        if not isinstance(card, dict) or not all(isinstance(card.get(key), str)
                                                  for key in ("id", "topic_id", "title", "text", "status")):
            raise ValueError("主动卡片字段无效")
        with self.lock:
            rows = self.cards()
            if any(row["id"] == card["id"] for row in rows):
                return card
            rows.append(card)
            self._write_cards(rows[-200:] if len(rows) > 300 else rows)
            return card

    def mark_sent(self, card_id, sent_at):
        """card_id/sent_at 为卡片 ID 和播报时间；原子更新已播状态。"""
        if not isinstance(card_id, str) or type(sent_at) not in (int, float):
            raise ValueError("卡片标记参数无效")
        with self.lock:
            rows = self.cards()
            found = any(row["id"] == card_id for row in rows)
            if not found:
                raise KeyError(card_id)
            self._write_cards([{**row, "status": "sent", "sent_at": sent_at}
                               if row["id"] == card_id else row for row in rows])

    def has_budget(self, now, maximum):
        """now/maximum 为毫秒时间和每日上限；判断当日剩余额度。"""
        if type(now) not in (int, float) or type(maximum) is not int or maximum < 1:
            raise ValueError("研究预算参数无效")
        with self.lock:
            value = self.state()
            day = datetime.fromtimestamp(now / 1000).astimezone().strftime("%Y-%m-%d")
            return (value["searches"] if value["day"] == day else 0) < maximum

    def consume_budget(self, now):
        """now 为毫秒时间；原子增加对应日期的研究次数。"""
        if type(now) not in (int, float):
            raise ValueError("研究时间无效")
        with self.lock:
            value = self.state()
            day = datetime.fromtimestamp(now / 1000).astimezone().strftime("%Y-%m-%d")
            searches = value["searches"] if value["day"] == day else 0
            self.set_state({"day": day, "searches": searches + 1})

    def skipped(self, key, now):
        """key/now 为推断键和毫秒时间；判断是否仍在跳过期。"""
        if not isinstance(key, str) or len(key) > 200 or type(now) not in (int, float):
            raise ValueError("推断键无效")
        with self.lock:
            until = self._read_json("skip.json", {}).get(key, 0)
            return type(until) in (int, float) and until > now

    def skipped_keys(self, keys, now):
        """keys/now 为推断键列表和毫秒时间；一次性返回仍在跳过期的键。"""
        if not isinstance(keys, list) or len(keys) > 500 or type(now) not in (int, float) or any(
                not isinstance(key, str) or len(key) > 200 for key in keys):
            raise ValueError("推断键列表无效")
        with self.lock:
            rows = self._read_json("skip.json", {})
            return [key for key in keys if type(rows.get(key)) in (int, float) and rows[key] > now]

    def mark_skipped(self, key, until):
        """key/until 为推断键和截止毫秒；零表示清除跳过期。"""
        if not isinstance(key, str) or not key or len(key) > 200 or type(until) not in (int, float):
            raise ValueError("推断跳过参数无效")
        with self.lock:
            rows = self._read_json("skip.json", {})
            rows[key] = until
            self._write_json("skip.json", rows)

    def force_requested(self, kind):
        """kind 为 once 或 nudge；读取现有强制标记。"""
        if kind not in ("once", "nudge"):
            raise ValueError("强制标记类型无效")
        return (self.home / ("force-" + kind)).exists()

    def clear_force(self, kind):
        """kind 为 once 或 nudge；清除已处理的强制标记。"""
        if kind not in ("once", "nudge"):
            raise ValueError("强制标记类型无效")
        (self.home / ("force-" + kind)).unlink(missing_ok=True)

    def call(self, operation, params):
        """operation/params 为固定状态操作与参数；只开放列举的动作。"""
        if not isinstance(params, dict):
            raise ValueError("主动状态参数无效")
        actions = {
            "state": lambda: self.state(),
            "set_state": lambda: self.set_state(params.get("patch")),
            "cards": lambda: self.cards(),
            "append_card": lambda: self.append_card(params.get("card")),
            "mark_sent": lambda: self.mark_sent(params.get("id"), params.get("at")),
            "has_budget": lambda: self.has_budget(params.get("now"), params.get("max")),
            "consume_budget": lambda: self.consume_budget(params.get("now")),
            "skipped": lambda: self.skipped(params.get("key"), params.get("now")),
            "skipped_keys": lambda: self.skipped_keys(params.get("keys"), params.get("now")),
            "mark_skipped": lambda: self.mark_skipped(params.get("key"), params.get("until")),
            "force_requested": lambda: self.force_requested(params.get("kind")),
            "clear_force": lambda: self.clear_force(params.get("kind")),
        }
        if operation not in actions:
            raise ValueError("未知主动状态操作")
        return actions[operation]()
