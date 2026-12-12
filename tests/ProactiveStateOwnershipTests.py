"""功能：验证主动研究状态迁入主动服务后的旧数据兼容与并发写入。
实现：临时目录中创建既有 JSON/JSONL 文件，直接检查真实仓储的水位与卡片结果。
注册参数：无；每个测试使用独立临时目录，不访问生产状态。
"""
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from proactive.ProactiveStateRepository import ProactiveStateRepository


class ProactiveStateOwnershipTests(unittest.TestCase):
    """主动研究仓储迁移回归。"""

    def test_existing_files_and_concurrent_budget(self):
        """从原路径读取状态与卡片，并确认多个写线程不会丢失预算次数。"""
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {"DSH_HOME": home}):
            path = Path(home) / "proactive"
            path.mkdir()
            now = 1797030000000
            day = datetime.fromtimestamp(now / 1000).astimezone().strftime("%Y-%m-%d")
            path.joinpath("state.json").write_text(
                json.dumps({"version": 1, "day": day, "searches": 2,
                            "next_research_at": 1797030000000}), encoding="utf-8")
            path.joinpath("cards.jsonl").write_text(
                json.dumps({"id": "old-1", "text": "旧卡片", "status": "pending"}) + "\n",
                encoding="utf-8")
            store = ProactiveStateRepository(home)
            self.assertEqual(store.state()["searches"], 2)
            self.assertEqual(store.cards()[0]["text"], "旧卡片")
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(store.consume_budget, [now] * 24))
            self.assertEqual(store.state()["searches"], 26)
            self.assertEqual(json.loads(path.joinpath("state.json").read_text(encoding="utf-8"))["searches"], 26)

    def test_invalid_state_does_not_get_overwritten(self):
        """旧状态损坏时显式失败，并保留原文件供人工恢复。"""
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {"DSH_HOME": home}):
            path = Path(home) / "proactive" / "state.json"
            path.parent.mkdir()
            path.write_text("{broken", encoding="utf-8")
            store = ProactiveStateRepository(home)
            with self.assertRaises(RuntimeError):
                store.set_state({"searches": 3})
            self.assertEqual(path.read_text(encoding="utf-8"), "{broken")
