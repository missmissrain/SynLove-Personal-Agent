"""功能：验证在线事实漂移保留 True/False/None 三态。

注册参数：无；只使用内存快照，不连接 Facts 或终端。
"""
import unittest

from presenceState.DriftScorer import DriftScorer


class DriftScorerTests(unittest.TestCase):
    """在线状态从未知、在线和离线之间变化时都要触发漂移。"""

    def test_online_unknown_transition_is_detected(self):
        """无参数；未知与离线、在线均保持可区分并产生 onlineChanged。"""
        scorer = DriftScorer()
        previous = {"at": 10, "devices": [{"id": "pc", "online": None}]}
        for value in (False, True):
            current = {"at": 20, "devices": [{"id": "pc", "online": value}]}
            result = scorer.score(current, previous)
            self.assertIn("onlineChanged", {row["code"] for row in result["reasons"]})


if __name__ == "__main__":
    unittest.main()
