"""功能：对 update 分支 crawler MCP 执行真实公网任务与安全边界任务。
实现：启动真实 PluginService（非协议夹具），访问公开网页/RSS，并记录每步回执、耗时、资源和原始响应。
注册参数：无；网络目标来自测试用例，临时数据目录在进程退出时清理。
"""
import json
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from kernel.transport.HttpJson import JsonHttpClient, encode_json
from pluginService.service.PluginService import PluginService


class CrawlerRealTaskAcceptance:
    """启动 update 插件服务并执行 crawler 的真实网络任务。"""

    def __init__(self):
        """创建临时服务根目录、插件服务和结果容器。"""
        self.temp = tempfile.TemporaryDirectory(prefix="CrawlerRealTask-")
        self.root = Path(self.temp.name)
        shutil.copytree(ROOT / "pluginService", self.root / "pluginService")
        (self.root / "runtime").mkdir()
        self.service = PluginService(self.root, port=0)
        self.worker = threading.Thread(target=self.service.serve_forever,
                                       daemon=True, name="CrawlerRealTaskService")
        self.rows = []

    def call(self, name, arguments, case):
        """name/arguments/case 为 MCP 工具、输入和用例名；执行并记录真实回执。"""
        payload = {"jsonrpc": "2.0", "id": case, "method": "tools/call",
                   "params": {"name": name, "arguments": arguments}}
        client = JsonHttpClient(
            f"http://127.0.0.1:{self.service.server.server_port}",
            timeout=120, redirect=False)
        process = psutil.Process()
        before = process.memory_info().rss
        started = time.perf_counter()
        status = 0
        raw = ""
        error = ""
        try:
            status, data = client.request_response(
                "POST", "/mcp/crawler", encode_json(payload),
                accept_errors=True, limit=3 * 1024 * 1024)
            raw = data.decode("utf-8", "replace")
        except Exception as exc:  # 记录真实网络/服务错误，不伪装为成功
            error = f"{type(exc).__name__}: {exc}"
        elapsed = round((time.perf_counter() - started) * 1000)
        after = process.memory_info().rss
        row = {
            "case": case,
            "tool": name,
            "input": arguments,
            "httpStatus": status,
            "elapsedMs": elapsed,
            "rssBeforeBytes": before,
            "rssAfterBytes": after,
            "rssDeltaBytes": after - before,
            "error": error,
            "rawReceipt": raw,
        }
        self.rows.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        return row

    def run(self):
        """启动服务、执行真实任务、写入证据并释放临时服务资源。"""
        self.worker.start()
        deadline = time.perf_counter() + 10
        while self.service.server is None and time.perf_counter() < deadline:
            time.sleep(0.01)
        cases = [
            ("crawler_fetch", {"url": "https://example.com", "mode": "http",
                               "summarize": False, "limit": 5}, "raw-public-example"),
            ("crawler_fetch", {"url": "https://example.com", "mode": "http",
                               "summarize": False, "limit": 1}, "raw-limit-one"),
            ("crawler_fetch", {"url": "https://example.com", "mode": "http",
                               "summarize": False, "limit": 50}, "raw-limit-fifty"),
            ("crawler_text", {"url": "https://example.com", "maxChars": 400},
             "text-public-example"),
            ("crawler_feed", {"route": "https://hnrss.org/frontpage",
                              "limit": 3}, "feed-public-rss"),
            ("crawler_feed", {"route": "https://planet.mozilla.org/atom.xml",
                              "limit": 2}, "feed-public-atom"),
            ("crawler_feed", {"route": "relative/test", "limit": 2},
             "feed-unregistered-rsshub"),
            ("crawler_fetch", {"url": "http://127.0.0.1:8830/health", "mode": "http"},
             "reject-private-address"),
            ("crawler_fetch", {"url": "ftp://example.com/file", "mode": "http"},
             "reject-non-http"),
            ("crawler_fetch", {"url": "https://httpbin.org/redirect/1", "mode": "http"},
             "reject-redirect"),
            ("crawler_fetch", {"url": "https://httpbin.org/bytes/2100000", "mode": "http"},
             "reject-over-two-mebibytes"),
            ("crawler_fetch", {"url": "https://example.com", "mode": "browser",
                               "summarize": True, "limit": 5}, "browser-summary"),
        ]
        for name, arguments, case in cases:
            self.call(name, arguments, case)
        self.service.server.shutdown()
        self.worker.join(10)
        self.service.schedule.close()
        self.service.app.close()
        evidence = {
            "schema": 1,
            "status": "partial",
            "source": "update-20261130",
            "execution": "real_update_plugin_service_public_network",
            "command": "D:/py39/python.exe -X utf8 tools/acceptance/CrawlerRealTaskAcceptance.py",
            "target": "Plugins MCP crawler_fetch/crawler_text/crawler_feed",
            "observations": self.rows,
            "limits": [
                "生产服务器 8830 仍为旧入口，/mcp 返回404，未将本地 update 结果冒充生产通过",
                "browser 任务按实际浏览器依赖结果记账",
            ],
        }
        out = ROOT / "docs" / "证据" / "CrawlerUpdate真实公网任务续测20261221.json"
        out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": "partial", "evidence": str(out),
                          "cases": len(self.rows)}, ensure_ascii=False))
        self.temp.cleanup()


if __name__ == "__main__":
    CrawlerRealTaskAcceptance().run()
