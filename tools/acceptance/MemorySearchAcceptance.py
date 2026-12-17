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
        process = __import__("psutil").Process()
        cpu_start = sum(process.cpu_times()[:2])
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.service.server.server_port}/mcp",
            data=json.dumps(payload).encode(), method="POST",
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=10) as response:
            raw = response.read().decode("utf8")
            status = response.status
        row = {"input": payload, "status": status, "receipt": json.loads(raw),
               "elapsedMs": round((time.perf_counter() - start) * 1000),
               "rssBytes": process.memory_info().rss, "pid": process.pid,
               "cpuMs": round((sum(process.cpu_times()[:2]) - cpu_start) * 1000),
               "gpu": "此链路仅执行CPU存储和检索"}
        self.rows.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        result = row["receipt"]["result"]
        assert status == 200 and not result.get("isError")
        return result["structuredContent"]

    def run(self):
        """经 MCP 写入跨页记录与旧记录，验证时间窗、排序及复合关键词。"""
        self.worker.start()
        try:
            deadline = time.monotonic() + 10
            while self.service.server is None and time.monotonic() < deadline:
                time.sleep(.01)
            stamp = int(time.time() * 1000) - 300000
            today = time.strftime("%Y-%m-%d", time.localtime(stamp / 1000))
            for index in range(105):
                self.call("memory_append", {"entry": {"id": f"memory-search-{index}", "date": today,
                    "ts": stamp + index, "role": "user", "channel": "acceptance",
                    "text": f"隔离搜索验收关键字 SynLoveMemoryProbe ID{index:03d}"}})
            old = stamp - 3 * 86400000
            self.call("memory_append", {"entry": {"id": "old", "ts": old,
                "date": time.strftime("%Y-%m-%d", time.localtime(old / 1000)),
                "role": "user", "text": "SynLoveMemoryProbe OldOnly"}})
            hit = self.call("self_memory_search", {"query": "SynLoveMemoryProbe", "days": 1, "limit": 1})
            empty = self.call("self_memory_search", {"query": "AbsentMemoryProbe", "days": 1, "limit": 10})
            assert "找到 1 条" in hit["text"] and "ID104" in hit["text"]
            assert "没有找到" in empty["text"]
            across = self.call("self_memory_search", {"query": "SynLoveMemoryProbe", "days": 1, "limit": 50})
            assert len(across["text"].splitlines()) == 51
            assert "ID055" in across["text"] and "ID104" in across["text"]
            assert "ID054" not in across["text"] and "OldOnly" not in across["text"]
            compound = self.call("self_memory_search", {"query": "synlovememoryprobe id104", "days": 1})
            assert "找到 1 条" in compound["text"] and "ID104" in compound["text"]
            excluded = self.call("self_memory_search", {"query": "OldOnly", "days": 1})
            included = self.call("self_memory_search", {"query": "OldOnly", "days": 7})
            assert "没有找到" in excluded["text"] and "找到 1 条" in included["text"]
            zero = self.call("self_memory_search", {"query": "SynLoveMemoryProbe", "days": 0})
            assert "没有找到" in zero["text"]
            window = self.call("memory_read_window", {"since": stamp, "until": stamp + 105,
                "offset": 0, "limit": 100})
            second_page = self.call("memory_read_window", {"since": stamp, "until": stamp + 105,
                "offset": window["nextOffset"], "limit": 100})
            exact = self.call("memory_read_window", {"since": stamp + 104, "until": stamp + 105,
                "limit": 100})
            empty_window = self.call("memory_read_window", {"since": stamp + 105, "until": stamp + 106,
                "limit": 100})
            assert len(window["entries"]) == 100 and window["nextOffset"] == 100
            assert len(second_page["entries"]) == 5 and second_page["nextOffset"] is None
            assert len(exact["entries"]) == 1 and exact["entries"][0]["id"] == "memory-search-104"
            assert empty_window["entries"] == [] and empty_window["nextOffset"] is None
            evidence = {"schema": 1, "status": "passed", "source": "update-20261130",
                        "testId": "N3-05", "target": "Plugins MCP → memory → self_memory_search",
                        "observations": self.rows, "isolatedRoot": str(self.root),
                        "result": {"limitedHit": hit, "emptyHit": empty, "crossPage": across,
                                   "compound": compound, "excluded": excluded, "included": included,
                                   "zeroDays": zero, "window": window, "secondPage": second_page,
                                   "exact": exact, "emptyWindow": empty_window}, "recordsWritten": 106,
                        "limits": ["隔离临时目录", "不读取生产时间线"]}
            out = ROOT / "docs" / "证据" / "记忆MCP跨页与时间窗口真实验收.json"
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
