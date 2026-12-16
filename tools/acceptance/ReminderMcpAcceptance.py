"""功能：真实通过 Plugins MCP 验收隔离提醒的创建、查询、延期和删除。
实现：生产 PluginService/PluginMcp 与提醒插件使用临时数据目录，记录每个 MCP 回执和资源。
注册参数：无；提醒文本为隔离测试内容，不向任何消息通道投递。
"""
import json
import tempfile
import threading
import time
import re
import urllib.error
import urllib.request
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from pluginService.service.PluginService import PluginService


class ReminderMcpAcceptance:
    """启动生产插件入口并保存提醒状态变化。"""

    def __init__(self):
        """创建临时项目根和回执列表。"""
        self.temp = tempfile.TemporaryDirectory(prefix="ReminderMcpAcceptance-")
        self.root = Path(self.temp.name)
        import shutil
        shutil.copytree(ROOT / "pluginService", self.root / "pluginService")
        (self.root / "runtime").mkdir()
        self.service = PluginService(self.root, port=0)
        self.worker = threading.Thread(target=self.service.serve_forever, daemon=True)
        self.rows = []

    def call(self, name, args):
        """name/args 为 MCP 工具和参数，返回真实 JSON-RPC 回执并记录耗时。"""
        payload = {"jsonrpc": "2.0", "id": str(len(self.rows) + 1), "method": "tools/call",
                   "params": {"name": name, "arguments": args}}
        begin = time.perf_counter()
        request = urllib.request.Request(f"http://127.0.0.1:{self.service.server.server_port}/mcp",
                                          data=json.dumps(payload).encode(), method="POST",
                                          headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                status, raw = response.status, response.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            status, raw = error.code, error.read().decode("utf-8")
        row = {"input": payload, "status": status, "rawReceipt": raw,
               "elapsedMs": round((time.perf_counter() - begin) * 1000),
               "rssBytes": __import__("psutil").Process().memory_info().rss}
        row["receipt"] = json.loads(raw)
        self.rows.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        return row["receipt"]

    def run(self):
        """触发添加、列出、延期、删除和非法参数回执。"""
        self.worker.start()
        deadline = time.perf_counter() + 10
        while self.service.server is None and time.perf_counter() < deadline:
            time.sleep(.01)
        added = self.call("remind_add", {"text": "隔离提醒验收，不发送", "inSeconds": 3600})
        text = added["result"]["content"][0]["text"]
        reminder_id = int(re.search(r"#(\d+)", text).group(1))
        listed = self.call("remind_list", {})
        assert "隔离提醒验收" in listed["result"]["content"][0]["text"]
        moved = self.call("remind_reschedule", {"id": reminder_id, "inSeconds": 7200})
        assert "已调整提醒" in moved["result"]["content"][0]["text"]
        invalid = self.call("remind_reschedule", {"id": reminder_id, "at": "bad"})
        assert invalid["result"].get("isError") is True
        deleted = self.call("remind_delete", {"id": reminder_id})
        assert "已删除" in deleted["result"]["content"][0]["text"]
        empty = self.call("remind_list", {})
        assert "没有待触发" in empty["result"]["content"][0]["text"]
        self.service.server.shutdown(); self.worker.join(5); self.service.schedule.close(); self.service.app.close()
        evidence = {"schema": 1, "status": "passed", "source": "update-20261130",
                    "command": "D:/py39/python.exe -X utf8 tools/acceptance/ReminderMcpAcceptance.py",
                    "target": "Plugins MCP → reminders Plugin → ReminderRepository", "observations": self.rows,
                    "limits": ["隔离临时数据库", "不触发 Channels 投递"]}
        out = ROOT / "docs" / "证据" / "提醒插件MCP真实增删改查实测20261216.json"
        out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": "passed", "evidence": str(out)}, ensure_ascii=False))
        try: self.temp.cleanup()
        except OSError: pass


if __name__ == "__main__":
    ReminderMcpAcceptance().run()
