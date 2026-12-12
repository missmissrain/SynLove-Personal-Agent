"""功能：验证主动服务研究迁移后的持久预算、记忆调用和投递状态。
实现：临时主动仓储与注入跨服务替身；不调用真实模型、网络或消息通道。
注册参数：无；测试目录和提示词由用例创建。
"""
import shutil
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from proactive.ProfileRhythm import ProfileRhythm
from proactive.ProactiveDelivery import ProactiveDelivery
from proactive.ProactiveResearchTick import ProactiveResearchTick
from proactive.ProactiveResearcher import ProactiveResearcher
from proactive.ProactiveResearchGateway import ProactiveResearchGateway
from proactive.ProactiveStateRepository import ProactiveStateRepository
from pluginService.plugins.memory.NotebookRepository import NotebookRepository
from pluginService.plugins.memory.GraphRepository import GraphRepository


class ProactiveResearchExecutionTests(unittest.TestCase):
    """主动研究真实状态机与播报边界回归。"""

    def test_last_user_at_handles_empty_days_and_keeps_latest_timestamp(self):
        """无参数；空日与仅助手记录不阻断研究，多日扫描保持最近用户时间。"""
        catalog = Mock()
        catalog.get_service.return_value = {"baseURL": "http://127.0.0.1:1/v1", "timeoutSeconds": 1}
        for pages, expected in (([], None), ([[], [{"role": "assistant", "ts": 900}]], None),
                                ([[{"role": "user", "ts": 800}], [],
                                  [{"role": "user", "ts": 400}]], 800)):
            with self.subTest(pages=pages):
                memory = Mock()
                memory.call.side_effect = [{"days": [{"date": str(i)} for i in range(len(pages))]}] + [
                    {"entries": entries} for entries in pages]
                gateway = ProactiveResearchGateway(".", catalog, memory=memory,
                    crawler=Mock(), model=Mock(), channel=Mock())
                self.assertEqual(gateway.last_user_at(), expected)

    def setUp(self):
        """无参数；清除生产数据根覆盖，所有状态只写当前临时项目。"""
        env = patch.dict(os.environ, {"DSH_HOME": ""})
        env.start()
        self.addCleanup(env.stop)

    def test_notebook_retry_keeps_single_entry_for_stable_id(self):
        """跨服务请求重试使用相同条目 ID 时只写一次，保留首次内容。"""
        with TemporaryDirectory() as folder:
            repository = NotebookRepository(folder)
            payload = {"id": "note-inference-stable", "topic_id": "inference-travel",
                       "kind": "inference", "title": "旅行", "summary": "首次资料",
                       "sources": ["https://example.test"], "created_at": 1797033600000,
                       "fresh_hours": 96}
            first = repository.append(payload)
            second = repository.append({**payload, "summary": "重试时重复生成"})
            self.assertEqual(first, second)
            self.assertEqual(len(repository.entries()), 1)

    def test_failed_forced_tick_keeps_force_marker(self):
        """跨服务读失败时保留手动触发，待服务恢复后重试。"""
        with TemporaryDirectory() as folder:
            prompts = Path(folder) / "prompts"
            prompts.mkdir()
            source = Path(__file__).resolve().parents[1] / "prompts"
            for name in ("InferenceResearch.md", "InferenceDigest.md", "NotebookNudge.md"):
                shutil.copy2(source / name, prompts / name)
            state = ProactiveStateRepository(folder)
            marker = state.home / "force-once"
            marker.touch()
            gateway = Mock()
            gateway.graph.side_effect = RuntimeError("memory unavailable")
            tick = ProactiveResearchTick(folder, state=state, gateway=gateway)
            with self.assertRaises(RuntimeError):
                tick.run_once()
            self.assertTrue(marker.exists())

    def test_research_recovers_card_after_notebook_write(self):
        """记事簿已写但卡片写入失败后，下一轮复用原文和 ID 补齐卡片。"""
        with TemporaryDirectory() as folder:
            root = Path(folder)
            prompts = root / "prompts"
            prompts.mkdir()
            source = Path(__file__).resolve().parents[1] / "prompts"
            for name in ("InferenceResearch.md", "InferenceDigest.md"):
                shutil.copy2(source / name, prompts / name)
            now = 1797033600000
            state = ProactiveStateRepository(root)
            state.set_state({"next_research_at": now})
            gateway = Mock()
            gateway.graph.return_value = {
                "id": "p2", "name": "主人",
                "notes": "推断-旅行：想了解伊斯坦布尔机票价格（高，2026-12，未调研）"}
            gateway.notebook.return_value = {"entries": [{
                "id": "note-inference-recovery", "topic_id": "inference-旅行",
                "title": "旅行", "summary": "已生成的研究正文",
                "sources": ["https://example.test"], "created_at": now - 1000,
                "fresh_hours": 96}]}
            result = ProactiveResearcher(root, gateway, state).run_due(now)
            self.assertEqual(result["status"], "success")
            self.assertEqual(state.cards()[0]["id"], "proactive-recovery")
            gateway.complete.assert_not_called()

    def test_force_bypasses_cold_start_wait(self):
        """手动触发在首次运行时立即进入候选查询，不丢失请求。"""
        with TemporaryDirectory() as folder:
            root = Path(folder)
            prompts = root / "prompts"
            prompts.mkdir()
            source = Path(__file__).resolve().parents[1] / "prompts"
            for name in ("InferenceResearch.md", "InferenceDigest.md"):
                shutil.copy2(source / name, prompts / name)
            gateway = Mock()
            gateway.graph.return_value = {"id": "p2", "name": "主人", "notes": ""}
            gateway.notebook.return_value = {"entries": []}
            result = ProactiveResearcher(root, gateway, ProactiveStateRepository(root)).run_due(
                1797033600000, force=True)
            self.assertEqual(result["status"], "no_candidate")
            gateway.graph.assert_called_once()

    def test_graph_mark_keeps_new_notes_written_during_research(self):
        """调研期间新增的画像内容在原子标记后仍完整保留。"""
        with TemporaryDirectory() as folder:
            graph = GraphRepository(folder)
            original = "推断-旅行：想了解伊斯坦布尔机票价格（高，2026-12，未调研）"
            graph.upsert_person({"name": "主人", "notes": original})
            graph.upsert_person({"name": "主人", "notes": original + "\n新增：偏好夜间航班"})
            result = graph.mark_inference_researched("旅行", "2026-12-12")
            self.assertTrue(result["updated"])
            notes = graph.snapshot()["nodes"][0]["notes"]
            self.assertIn("已调研 2026-12-12", notes)
            self.assertIn("新增：偏好夜间航班", notes)

    def test_research_persists_budget_and_uses_plugin_gateway(self):
        """冷启动、研究成功与重启后水位均由主动仓储和跨服务出口承载。"""
        with TemporaryDirectory() as folder:
            root = Path(folder)
            prompts = root / "prompts"
            prompts.mkdir()
            source = Path(__file__).resolve().parents[1] / "prompts"
            for name in ("InferenceResearch.md", "InferenceDigest.md"):
                shutil.copy2(source / name, prompts / name)
            entries = []
            gateway = Mock()
            gateway.graph.return_value = {
                "id": "p2", "name": "主人",
                "notes": "推断-旅行：想了解伊斯坦布尔机票价格（高，2026-12，未调研）"}
            gateway.complete.side_effect = lambda guidance, body: (
                "伊斯坦布尔往返机票\n近期价格" if "【最近查过】" in body
                else "目前查到含税往返机票价格。")
            gateway.search.return_value = [{"link": "https://example.test/travel",
                                            "title": "价格", "snippet": "含税往返"}]

            def notebook(operation, params=None):
                """operation/params 为记事簿操作；维护临时条目供下轮去重。"""
                if operation in ("notebook_entries", "notebook_recent"):
                    return {"entries": list(entries)}
                if operation == "notebook_append":
                    entries.append(dict(params))
                    return {"entry": params}
                raise AssertionError(operation)

            gateway.notebook.side_effect = notebook
            state = ProactiveStateRepository(root)
            researcher = ProactiveResearcher(root, gateway, state)
            now = 1797033600000
            self.assertEqual(researcher.run_due(now)["status"], "cold_start")
            due = state.state()["next_research_at"]
            self.assertEqual(researcher.run_due(due)["status"], "success")
            self.assertEqual(state.state()["searches"], 1)
            self.assertEqual(len(state.cards()), 1)
            gateway.mark_researched.assert_called_once()
            again = ProactiveResearcher(root, gateway, state)
            self.assertEqual(again.run_due(due + 1000)["status"], "not_due")
            self.assertEqual(len(entries), 1)

    def test_delivery_only_marks_card_after_channels_accepts(self):
        """通道入队失败时保留卡片；确认入队后才标记已播。"""
        with TemporaryDirectory() as folder:
            state = ProactiveStateRepository(folder)
            now = 1797033600000
            state.append_card({"id": "card-1", "topic_id": "test", "title": "标题",
                               "text": "播报内容", "status": "pending",
                               "created_at": now - 300000, "sources": []})
            gateway = Mock()
            gateway.notify.side_effect = [False, True]
            delivery = ProactiveDelivery(state, gateway)
            rhythm = ProfileRhythm()
            self.assertEqual(delivery.flush(now, now - 1000, rhythm, force=True)["status"], "delivery_failed")
            self.assertEqual(state.cards()[0]["status"], "pending")
            self.assertEqual(delivery.flush(now, now - 1000, rhythm, force=True)["status"], "sent")
            self.assertEqual(state.cards()[0]["status"], "sent")

    def test_tick_runs_inside_proactive_without_weixin_dispatch(self):
        """研究调度使用注入的服务客户端与策略，不访问微信管理入口。"""
        with TemporaryDirectory() as folder:
            state = ProactiveStateRepository(folder)
            gateway = Mock()
            gateway.graph.return_value = {"notes": ""}
            gateway.last_user_at.return_value = None
            researcher = Mock()
            researcher.run_due.return_value = {"status": "not_due"}
            delivery = Mock()
            delivery.flush.return_value = {"status": "empty"}
            nudge = Mock()
            nudge.flush.return_value = {"status": "empty"}
            tick = ProactiveResearchTick(folder, state=state, gateway=gateway,
                                         researcher=researcher, delivery=delivery, nudge=nudge)
            result = tick.run_once()
            self.assertTrue(result["ok"])
            self.assertEqual(result["research"]["status"], "not_due")
            researcher.run_due.assert_called_once()
            gateway.last_user_at.assert_called_once()


if __name__ == "__main__":
    unittest.main()
