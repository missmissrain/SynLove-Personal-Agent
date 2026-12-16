"""功能：真实启动 update 插件服务，验收统一 MCP 注册、发现、参数校验、鉴权和资源边界。
实现：使用本机随机 HTTP 端口和临时插件数据目录，通过生产 PluginServiceApp/PluginMcp/PluginHttpHandler 发送请求。
注册参数：无；不连接外部平台，不执行不可逆操作，所有请求和资源写入本轮证据。
"""
import json
import os
import sys
import tempfile
import time
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from pluginService.service.PluginService import PluginService
from kernel.transport.HttpJson import JsonHttpClient, encode_json


class PluginMcpBoundaryAcceptance:
    """运行真实插件 HTTP 服务并保存每个边界场景的完整回执。"""

    def __init__(self):
        """初始化隔离目录、服务和资源采样。"""
        self.started = time.perf_counter()
        self.rows = []
        self.temp = tempfile.TemporaryDirectory(prefix="PluginMcpAcceptance-")
        self.root = Path(self.temp.name)
        import shutil
        shutil.copytree(ROOT / "pluginService", self.root / "pluginService")
        (self.root / "runtime").mkdir()
        self.service = PluginService(self.root, port=0)
        self.service.token = "fixture-plugin-token"
        self.worker = threading.Thread(target=self.service.serve_forever, daemon=True)

    def request(self, path, payload=None, headers=None):
        """path/payload/headers 为 HTTP 输入，返回状态、原始正文和耗时。"""
        begin = time.perf_counter()
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        auth_header = (headers or {}).get("Authorization")
        request_token = auth_header[7:] if isinstance(auth_header, str) and auth_header.startswith("Bearer ") else "fixture-plugin-token"
        client = JsonHttpClient(f"http://127.0.0.1:{self.service.server.server_port}",
                                token=request_token, timeout=20, redirect=False)
        try:
            status, raw_bytes = client.request_response("POST" if payload is not None else "GET", path,
                encode_json(payload), headers=headers, accept_errors=True)
            raw = raw_bytes.decode("utf-8", "replace")
        except Exception as error:
            status, raw = 0, f"{type(error).__name__}: {error}"
        row = {"target": f"Plugins HTTP {path}", "input": payload, "status": status,
               "rawReceipt": raw, "elapsedMs": round((time.perf_counter() - begin) * 1000),
               "rssBytes": __import__("psutil").Process().memory_info().rss,
               "cpuMs": round(__import__("time").process_time() * 1000)}
        try:
            row["receipt"] = json.loads(raw)
        except Exception:
            row["receipt"] = None
        self.rows.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        return row

    def run(self):
        """启动真实服务并触发发现、全部工具登记及安全边界任务。"""
        self.worker.start()
        deadline = time.perf_counter() + 10
        while self.service.server is None and time.perf_counter() < deadline:
            time.sleep(.01)
        if self.service.server is None:
            raise RuntimeError("插件服务未启动")
        unauthenticated = self.request("/mcp", {"jsonrpc": "2.0", "id": "auth", "method": "ping", "params": {}},
                                       headers={"Authorization": "Bearer invalid-token"})
        assert unauthenticated["status"] == 401
        health = self.request("/health")
        assert health["status"] == 200 and health["receipt"]["ok"]
        listing = self.request("/mcp", {"jsonrpc": "2.0", "id": "list", "method": "tools/list", "params": {}})
        tools = listing["receipt"]["result"]["tools"]
        names = {tool["name"] for tool in tools}
        expected = sum(len(json.loads(path.read_text(encoding="utf-8-sig")).get("tools", []))
                       for path in (self.root / "pluginService" / "plugins").glob("*/plugin.json"))
        assert len(tools) == expected and expected >= 40
        resources = self.request("/mcp", {"jsonrpc": "2.0", "id": "resources", "method": "resources/list", "params": {}})
        assert resources["status"] == 200 and isinstance(resources["receipt"]["result"]["resources"], list)
        invalid = self.request("/mcp", {"jsonrpc": "2.0", "id": "bad", "method": "tools/call",
                                        "params": {"name": "weather_forecast", "arguments": {"latitude": 999}}})
        assert invalid["receipt"]["error"]["code"] == -32602
        unknown = self.request("/mcp", {"jsonrpc": "2.0", "id": "unknown", "method": "tools/call",
                                        "params": {"name": "does_not_exist", "arguments": {}}})
        assert unknown["receipt"]["error"]["code"] == -32602
        isolated = self.request("/mcp/crawler", {"jsonrpc": "2.0", "id": "cross", "method": "tools/call",
                                        "params": {"name": "weather_search", "arguments": {"query": "杭州"}}})
        assert isolated["receipt"]["error"]["code"] == -32602
        traversal = self.request("/mcp", {"jsonrpc": "2.0", "id": "read", "method": "resources/read",
                                           "params": {"uri": "plugin://memory/../../config/secrets.json"}})
        assert traversal["receipt"]["error"]["code"] in (-32602, -32603)
        invalid_json = self.request("/mcp", {"jsonrpc": "2.0", "id": "ping", "method": "ping", "params": {}})
        assert invalid_json["receipt"]["result"] == {}
        self.service.server.shutdown()
        self.worker.join(5)
        self.service.schedule.close()
        self.service.app.close()
        evidence = {"schema": 1, "status": "passed", "source": "update-20261130",
                    "command": "D:/py39/python.exe -X utf8 tools/acceptance/PluginMcpBoundaryAcceptance.py",
                    "target": "隔离 Plugins HTTP → PluginMcp → PluginLoader/PluginSkills",
                    "toolCount": expected, "toolNames": sorted(names), "observations": self.rows,
                    "limits": ["不连接外部平台", "未执行点歌、发送、桌面写操作"]}
        out = ROOT / "docs" / "证据" / "Plugins统一MCP注册与安全边界实测20261216.json"
        out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": "passed", "evidence": str(out), "toolCount": expected}, ensure_ascii=False))
        try:
            self.temp.cleanup()
        except OSError:
            pass


if __name__ == "__main__":
    PluginMcpBoundaryAcceptance().run()
