"""通过隔离 MCP 服务验收人物和关系幂等写入。无需参数。"""
import json
import os
import time

from PluginBusinessSmokeAcceptance import PluginBusinessSmokeAcceptance


class GraphMutationAcceptance(PluginBusinessSmokeAcceptance):
    """核对重复写入、称呼冲突和最终图谱状态。"""

    def graph_call(self, tool, args):
        """tool 为 MCP 动作，args 为参数。解析实际业务回执。"""
        row = self.call("memory", tool, args)
        result = row["receipt"]["result"]
        assert row["status"] == 200 and not result.get("isError")
        return result["structuredContent"]

    def run(self):
        """在隔离数据目录运行人物新增、改名、关系更新及边界用例。"""
        # 使用独立的部署目录结构与测试存储路径。
        (self.root / "repos").mkdir()
        catalog = self.root / "models" / "config"
        catalog.mkdir(parents=True)
        settings = {"version": 1, "services": {"plugins": {"timelineDir": "runtime/timeline", "graphDir": "runtime/graph"}}}
        (catalog / "serviceConfig.json").write_text(json.dumps(settings), encoding="utf-8")
        os.environ["SYNLOVE_MODEL_CONFIG_DIR"] = str(catalog)
        os.environ["SYNLOVE_MEMORY_TIMELINE_DIR"] = str(self.root / "runtime" / "timeline")
        os.environ["SYNLOVE_MEMORY_GRAPH_DIR"] = str(self.root / "runtime" / "graph")
        os.environ["DSH_HOME"] = str(self.root / "runtime" / "dsh")
        self.worker.start()
        try:
            deadline = time.monotonic() + 10
            while self.service.server is None:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Plugins 未启动")
                time.sleep(.01)
            person = {"name": "验收人物甲", "aliases": ["甲", "甲"]}
            first = self.graph_call("graph_upsert_person", {"person": person})["person"]
            repeated = self.graph_call("graph_upsert_person", {"person": person})["person"]
            assert repeated["id"] == first["id"] and repeated["aliases"] == ["甲"]
            new = self.graph_call("graph_upsert_person", {"person": {"id": first["id"], "name": "验收改名甲"}})["person"]
            assert new["id"] == first["id"] and "验收人物甲" in new["aliases"]
            second = self.graph_call("graph_upsert_person", {"person": {"name": "验收人物乙"}})["person"]
            edge = {"from": new["id"], "to": second["id"], "kind": "address", "label": "老师"}
            self.graph_call("graph_upsert_edge", {"edge": edge})
            self.graph_call("graph_upsert_edge", {"edge": edge})
            changed = self.graph_call("graph_upsert_edge", {"edge": {**edge, "label": "同事"}})["edge"]
            assert changed["label"] == "同事" and changed["previous_labels"] == ["老师"]
            assert self.graph_call("graph_upsert_edge", {"edge": {**edge, "to": "不存在"}})["edge"] is None
            graph = self.graph_call("graph_snapshot", {})
            assert len(graph["nodes"]) == 2 and len(graph["edges"]) == 1
            print(json.dumps({"passed": True, "pid": os.getpid(), "target": "隔离 Plugins MCP 图谱", "gpu": "CPU 业务链路"}))
        finally:
            if self.service.server is not None:
                self.service.server.shutdown()
                self.worker.join(5)
                self.service.schedule.close()
                self.service.app.close()
            self.temp.cleanup()


if __name__ == "__main__":
    GraphMutationAcceptance().run()
