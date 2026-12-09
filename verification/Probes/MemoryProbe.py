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
from pluginService.plugins.memory.MemoryClient import MemoryClient
from kernel.registry.ServiceCatalog import ServiceCatalog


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
        config = ServiceCatalog(root=self.root).get_service('facts')
        for name in ("capabilities", "services", "presence"):
            status, data, error = self.http.get_json(
                config['baseURL'].rstrip('/').removesuffix('/v1') + '/v1/facts/' + name,
                timeout=config['timeoutSeconds'])
            rows[name] = {"status": status, "ok": isinstance(data, dict) and data.get("ok") is not False}
            ok = ok and status == 200 and rows[name]["ok"]
        return ProbeResult("memory-facts", "事实服务读写接口", ok, json.dumps(rows, ensure_ascii=False)[:220],
                           rows, category="记忆")

    def _graph(self):
        """无参数；经记忆接口检查画像图谱与主人节点。"""
        try:
            nodes = MemoryClient(root=self.root).call("graph_snapshot", {})["nodes"]
        except Exception as error:
            return ProbeResult("memory-graph", "画像图谱", False, "记忆服务读取失败：" + type(error).__name__,
                               category="记忆")
        master = next((node for node in nodes if node.get("name") == "主人"), None)
        ok = len(nodes) >= 2 and master is not None
        detail = "节点 %d 个；主人备注 %d 字" % (len(nodes), len(str((master or {}).get("notes") or "")))
        return ProbeResult("memory-graph", "画像图谱", ok, detail,
                           {"nodes": len(nodes), "has_master": master is not None}, category="记忆")

    def _timeline(self):
        """无参数；经记忆接口检查最近的时间线日期索引。"""
        try:
            days = MemoryClient(root=self.root).call("memory_days", {"limit": 100})["days"]
        except Exception as error:
            return ProbeResult("memory-timeline", "时间线", False, "记忆服务读取失败：" + type(error).__name__,
                               category="记忆")
        today = time.strftime("%Y-%m-%d")
        hit = today if any(row.get("date") == today for row in days) else ""
        detail = "最近 %d 个记录日期；今天=%s" % (len(days), hit or "无")
        return ProbeResult("memory-timeline", "时间线", bool(days), detail,
                           {"files": len(days), "today": hit}, category="记忆")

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
