"""功能：通过 Plugins MCP 真实验收时间线写入和 self_memory_search 过滤。
实现：使用隔离服务根和临时图谱目录，不接触生产记忆。
注册参数：无。"""
import json
import os
import tempfile
import threading
import time
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from pluginService.service.PluginService import PluginService


class MemorySearchAcceptance:
    """验证时间线实际写入、关键词搜索和结果上限。"""

    def __init__(self):
        """创建隔离服务和数据目录。"""
        self.temp = tempfile.TemporaryDirectory(prefix="MemorySearchAcceptance-")
        self.root = Path(self.temp.name)
        import shutil
        shutil.copytree(ROOT / "pluginService", self.root / "pluginService")
        (self.root / "repos").mkdir()
        catalog = self.root / "models" / "config"
        catalog.mkdir(parents=True)
        settings = {"version": 1, "services": {"plugins": {
            "timelineDir": "runtime/timeline", "graphDir": "runtime/graph", "notebookDir": "runtime/notebook"}}}
        (catalog / "serviceConfig.json").write_text(json.dumps(settings), encoding="utf8")
        os.environ["SYNLOVE_MODEL_CONFIG_DIR"] = str(catalog)
        os.environ["SYNLOVE_MEMORY_TIMELINE_DIR"] = str(self.root / "runtime" / "timeline")
        os.environ["SYNLOVE_MEMORY_GRAPH_DIR"] = str(self.root / "runtime" / "graph")
        os.environ["DSH_HOME"] = str(self.root / "runtime" / "dsh")
        self.service = PluginService(self.root, port=0)
        self.worker = threading.Thread(target=self.service.serve_forever, daemon=True)
        self.rows = []

    def call(self, name, arguments):
        """name/arguments 为 MCP 工具和参数，返回结构化业务回执。"""
        import urllib.request
        payload = {"jsonrpc": "2.0", "id": str(len(self.rows) + 1), "method": "tools/call",
                   "params": {"name": name, "arguments": arguments}}
        start = time.perf_counter()
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.service.server.server_port}/mcp",
            data=json.dumps(payload).encode(), method="POST",
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=10) as response:
            raw = response.read().decode("utf8")
            status = response.status
        row = {"input": payload, "status": status, "receipt": json.loads(raw),
               "elapsedMs": round((time.perf_counter() - start) * 1000),
               "rssBytes": __import__("psutil").Process().memory_info().rss}
        self.rows.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        result = row["receipt"]["result"]
        assert status == 200 and not result.get("isError")
        return result["structuredContent"]

    def run(self):
        """写入两条隔离记录，执行搜索、限条数和无结果过滤。"""
        self.worker.start()
        try:
            deadline = time.monotonic() + 10
            while self.service.server is None and time.monotonic() < deadline:
                time.sleep(.01)
            today = time.strftime("%Y-%m-%d")
            for index in range(2):
                self.call("memory_append", {"entry": {"id": f"memory-search-{index}", "date": today,
                    "ts": int(time.time() * 1000) + index, "role": "user", "channel": "acceptance",
                    "text": f"隔离搜索验收关键字 SynLoveMemoryProbe {index}"}})
            hit = self.call("self_memory_search", {"query": "SynLoveMemoryProbe", "days": 1, "limit": 1})
            empty = self.call("self_memory_search", {"query": "AbsentMemoryProbe", "days": 1, "limit": 10})
            assert "找到 1 条" in hit["text"] and "SynLoveMemoryProbe" in hit["text"]
            assert "没有找到" in empty["text"]
            evidence = {"schema": 1, "status": "passed", "source": "update-20261130",
                        "testId": "N3-05", "target": "Plugins MCP → memory → self_memory_search",
                        "observations": self.rows, "isolatedRoot": str(self.root),
                        "result": {"limitedHit": hit, "emptyHit": empty},
                        "limits": ["隔离临时目录", "不读取生产时间线"]}
            out = ROOT / "docs" / "证据" / "记忆插件搜索过滤续测20261217.json"
            out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf8")
            print(json.dumps({"passed": True, "evidence": str(out)}, ensure_ascii=False))
        finally:
            if self.service.server is not None:
                self.service.server.shutdown()
                self.worker.join(5)
                self.service.schedule.close()
                self.service.app.close()
            self.temp.cleanup()


if __name__ == "__main__":
    MemorySearchAcceptance().run()
