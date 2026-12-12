"""功能：验证图谱计算从微信连接器迁到主动行动服务的关键语义。
实现：隔离记忆和模型接口，核对复合水位、失败重试及短协议写入。
注册参数：无；统一回归阶段由 unittest discover 执行。
"""
import unittest
from pathlib import Path
from unittest.mock import Mock

from proactive.GraphProtocol import GraphProtocol
from proactive.GraphTickService import GraphTickService
from proactive.GraphUpdater import GraphUpdater


class GraphTickTests(unittest.TestCase):
    """图谱增量链路与短协议的回归场景。"""

    def test_protocol_preserves_good_lines_and_reports_bad_lines(self):
        """无参数；中文短协议坏行不阻断同一批有效人物和关系。"""
        value = GraphProtocol().parse("人物|小林|阿林\n无关句\n关系|主人|小林|朋友\n未绑定|他|不确定")
        self.assertEqual([row["kind"] for row in value["facts"]],
                         ["person", "relation", "unresolved"])
        self.assertEqual(value["bad_lines"], ["无关句"])

    def test_graph_failure_keeps_watermark_then_recovers_same_timestamp(self):
        """无参数；模型失败不推进水位，成功后包含同毫秒新增记录 ID。"""
        memory = Mock()
        memory.backfill_status.return_value = None
        memory.watermark.side_effect = [(1000, {"old"}), (1000, {"old"})]
        memory.list_days.return_value = [{"date": "2026-12-10"}]
        memory.read_day.return_value = {"entries": [
            {"id": "old", "ts": 1000, "role": "user", "text": "旧记录"},
            {"id": "same", "ts": 1000, "role": "user", "text": "新记录"},
        ]}
        updater = Mock()
        updater.update.side_effect = [RuntimeError("模型失联"), {"facts": 1}]
        service = GraphTickService(Path.cwd(), memory=memory, updater=updater, idle_hours=1)
        with self.assertRaisesRegex(RuntimeError, "模型失联"):
            service.run_once(now=5000000)
        memory.set_watermark.assert_not_called()
        self.assertEqual(service.run_once(now=5000000), {"facts": 1})
        self.assertEqual(memory.set_watermark.call_args.args, (1000, ["old", "same"]))
        self.assertEqual(updater.update.call_args.args[0][0]["text"], "新记录")

    def test_updater_writes_person_and_relation_through_memory_client(self):
        """无参数；图谱抽取只通过记忆接口写人物与关系，模型仅提供短协议。"""
        memory = Mock()
        memory.nodes.return_value = [{"id": "owner", "name": "主人"},
                                     {"id": "assistant", "name": "欣爱"}]
        memory.find.return_value = None
        memory.upsert_edge.return_value = {"from": "主人", "to": "小林"}
        model = Mock()
        model.infer_candidates.side_effect = [
            {"value": "人物|小林|阿林\n关系|主人|小林|朋友", "provider": "p", "model": "m"},
            {"value": "无", "provider": "p", "model": "m"},
        ]
        root = Path(__file__).resolve().parents[1]
        result = GraphUpdater(root, memory=memory, model=model).update([
            {"date": "2026-12-10", "role": "user", "text": "我的朋友小林"}])
        self.assertEqual(result["facts"], 2)
        self.assertIn("小林", result["people_created"])
        self.assertEqual(result["relations_created"], 1)
        memory.ensure_center.assert_called_once()
        self.assertEqual(memory.upsert_person.call_args.args[0]["name"], "小林")


if __name__ == "__main__":
    unittest.main()
