"""记忆与画像探测。

功能：确认事实服务、画像图谱、时间线、记事簿四类记忆载体可读且非空。
注册参数：root 为仓库根，http 为 HttpProbe，settings 为配置。
默认参数：无。
"""

import io
import json
import os
import time

from verification.ProbeResult import ProbeResult


class MemoryProbe:
    """事实、画像、时间线与记事簿。"""

    def __init__(self, root, http, settings):
        """root 为仓库根；http 为 HttpProbe；settings 预留。"""
        self.root = root
        self.http = http
        self.settings = settings

    def run(self):
        """无参数；返回记忆类 ProbeResult 列表。"""
        return [self._facts(), self._graph(), self._timeline(), self._notebook()]

    def _facts(self):
        """无参数；检查事实服务的能力与服务清单接口。"""
        rows = {}
        ok = True
        for name in ("capabilities", "services", "presence"):
            status, data, error = self.http.get_json(
                "http://127.0.0.1:8802/v1/facts/" + name, timeout=8)
            rows[name] = {"status": status, "ok": isinstance(data, dict) and data.get("ok") is not False}
            ok = ok and status == 200 and rows[name]["ok"]
        return ProbeResult("memory-facts", "事实服务读写接口", ok, json.dumps(rows, ensure_ascii=False)[:220],
                           rows, category="记忆")

    def _graph(self):
        """无参数；检查画像图谱节点与主人节点。"""
        path = os.path.join(self.root, "runtime", "dsh", "graph", "nodes.jsonl")
        if not os.path.isfile(path):
            return ProbeResult("memory-graph", "画像图谱", False, "缺少 nodes.jsonl：" + path,
                               category="记忆")
        nodes = []
        for line in io.open(path, encoding="utf-8", errors="replace").read().splitlines():
            if not line.strip():
                continue
            try:
                nodes.append(json.loads(line))
            except Exception:
                continue
        master = next((node for node in nodes if node.get("name") == "主人"), None)
        ok = len(nodes) >= 2 and master is not None
        detail = "节点 %d 个；主人备注 %d 字" % (len(nodes), len(str((master or {}).get("notes") or "")))
        return ProbeResult("memory-graph", "画像图谱", ok, detail,
                           {"nodes": len(nodes), "has_master": master is not None}, category="记忆")

    def _timeline(self):
        """无参数；检查当天时间线文件是否生成。"""
        days = os.path.join(self.root, "runtime", "dsh", "timeline", "days")
        if not os.path.isdir(days):
            return ProbeResult("memory-timeline", "时间线", False, "缺少时间线目录", category="记忆")
        today = time.strftime("%Y-%m-%d")
        files = sorted(os.listdir(days))
        hit = [name for name in files if today in name]
        ok = bool(files)
        detail = "共 %d 个日文件；今天=%s" % (len(files), hit[-1] if hit else "无")
        return ProbeResult("memory-timeline", "时间线", ok, detail,
                           {"files": len(files), "today": hit[-1] if hit else ""}, category="记忆")

    def _notebook(self):
        """无参数；检查记事簿最近条目。"""
        base = os.path.join(self.root, "runtime", "dsh", "notebook")
        if not os.path.isdir(base):
            return ProbeResult("memory-notebook", "记事簿", False, "缺少记事簿目录", category="记忆")
        count = 0
        latest = ""
        for name in os.listdir(base):
            if not name.endswith(".jsonl"):
                continue
            path = os.path.join(base, name)
            lines = [line for line in io.open(path, encoding="utf-8", errors="replace").read().splitlines() if line.strip()]
            count += len(lines)
            if lines:
                latest = lines[-1][:160]
        return ProbeResult("memory-notebook", "记事簿", count > 0, "条目 %d 条" % count,
                           {"count": count, "latest": latest}, category="记忆")
