"""功能：通过真实 Plugins MCP 入口执行各插件的业务冒烟任务。
实现：隔离启动 PluginService，对 crawler、memory、music、news、video、weather、windows 逐项发送可逆请求。
注册参数：无；使用临时数据根，不投递消息、不播放媒体、不修改真实终端。
"""
import json
import tempfile
import threading
import time
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from pluginService.service.PluginService import PluginService
from kernel.transport.HttpJson import JsonHttpClient, encode_json


class PluginBusinessSmokeAcceptance:
    """启动隔离插件服务并记录业务 MCP 回执。"""

    def __init__(self):
        """创建临时项目和回执列表。"""
        self.temp = tempfile.TemporaryDirectory(prefix="PluginBusinessSmoke-")
        self.root = Path(self.temp.name)
        import shutil
        shutil.copytree(ROOT / "pluginService", self.root / "pluginService")
        (self.root / "runtime").mkdir()
        self.service = PluginService(self.root, port=0)
        self.worker = threading.Thread(target=self.service.serve_forever, daemon=True)
        self.rows = []

    def call(self, plugin, name, arguments):
        """plugin/name/arguments 为 MCP 目标和参数，返回真实回执并保存资源采样。"""
        payload = {"jsonrpc": "2.0", "id": str(len(self.rows) + 1), "method": "tools/call",
                   "params": {"name": name, "arguments": arguments}}
        client = JsonHttpClient(f"http://127.0.0.1:{self.service.server.server_port}", timeout=18, redirect=False)
        begin = time.perf_counter()
        try:
            scoped = "/mcp/crawler" if plugin == "crawler" else "/mcp/weather" if plugin == "weather" else "/mcp"
            status, raw = client.request_response("POST", scoped,
                                                  encode_json(payload), accept_errors=True, limit=2 * 1024 * 1024)
            text = raw.decode("utf-8", "replace")
            receipt = json.loads(text)
        except Exception as error:
            status, text, receipt = 0, f"{type(error).__name__}: {error}", None
        row = {"plugin": plugin, "tool": name, "input": arguments, "status": status,
               "rawReceipt": text, "receipt": receipt,
               "elapsedMs": round((time.perf_counter() - begin) * 1000),
               "rssBytes": __import__("psutil").Process().memory_info().rss,
               "cpuMs": round(time.process_time() * 1000)}
        self.rows.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        return row

    def run(self):
        """启动服务并触发所有业务插件安全动作。"""
        self.worker.start()
        deadline = time.perf_counter() + 10
        while self.service.server is None and time.perf_counter() < deadline:
            time.sleep(.01)
        cases = [
            ("crawler", "crawler_text", {"url": "https://example.com", "maxChars": 400}),
            ("memory", "graph_snapshot", {}),
            ("memory", "notebook_call", {"operation": "notebook_entries", "params": {}}),
            ("music", "music_status", {}),
            ("news", "news_schedule", {"action": "get"}),
            ("video", "video_download", {"url": "http://127.0.0.1/private-test"}),
            ("weather", "weather_search", {"name": "杭州",}),
            ("windows", "windows_tools", {}),
        ]
        for plugin, name, arguments in cases:
            self.call(plugin, name, arguments)
        self.service.server.shutdown(); self.worker.join(5); self.service.schedule.close(); self.service.app.close()
        passed = sum(row["status"] == 200 and not row["receipt"].get("result", {}).get("isError", False)
                     for row in self.rows if row["receipt"])
        evidence = {"schema": 1, "status": "partial", "source": "update-20261130",
                    "command": "D:/py39/python.exe -X utf8 tools/acceptance/PluginBusinessSmokeAcceptance.py",
                    "target": "Plugins MCP → 各插件业务入口", "passedBusinessReceipts": passed,
                    "observations": self.rows,
                    "limits": ["隔离临时数据根", "不发送消息、不播放媒体、不操作真实终端"]}
        out = ROOT / "docs" / "证据" / "插件业务MCP当前实测20261216.json"
        out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": "partial", "evidence": str(out), "businessReceipts": passed}, ensure_ascii=False))
        try: self.temp.cleanup()
        except OSError: pass


if __name__ == "__main__":
    PluginBusinessSmokeAcceptance().run()
