"""功能：通过 reminders 插件实际验收到期扫描、投递失败保留和成功幂等。
实现：使用可控时钟与隔离 SQLite，不向外部通道发送。
注册参数：无。"""
import json
import tempfile
import time
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from pluginService.plugins.reminders.Plugin import Plugin


class ReminderDueAcceptance:
    """对同一到期提醒执行失败、成功和重复扫描。"""

    def run(self):
        """创建一条已到期提醒，检查失败保留和成功完成。"""
        with tempfile.TemporaryDirectory(prefix="ReminderDueAcceptance-") as folder:
            root = Path(folder)
            now = time.time()
            clock = lambda: now
            plugin = Plugin(root=root, clock=clock)
            created = plugin.add({"text": "隔离到期投递验收", "inSeconds": 1})
            plugin.repo.complete(1, "2000-01-01 00:00:00")
            # 重新建立一条真实的过去时间记录，避免等待墙上时钟。
            plugin.repo.add("隔离到期投递验收", time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 2)), None,
                            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 3)))
            calls = []
            failed = lambda text, key, expires: calls.append((text, key)) or {"ok": False, "detail": "隔离通道失败"}
            assert plugin.fire_due(failed) == 0
            assert len(plugin.repo.pending()) == 1
            successful = lambda text, key, expires: calls.append((text, key)) or {"ok": True}
            assert plugin.fire_due(successful) == 1
            assert plugin.fire_due(successful) == 0
            snapshot = plugin.repo.snapshot()
            result = {"passed": snapshot["total"] == 0 and len(calls) == 2,
                      "created": created, "calls": calls, "snapshot": snapshot,
                      "target": "ReminderRepository → ReminderScheduler", "rssBytes": __import__("psutil").Process().memory_info().rss}
            assert result["passed"]
            evidence = {"schema": 1, "status": "passed", "source": "update-20261130", "testId": "N6-04",
                        "target": result["target"], "input": {"text": "隔离到期投递验收", "expired": True},
                        "receipt": result, "limits": ["隔离 SQLite", "sender 为可控协议适配器"]}
            out = ROOT / "docs" / "证据" / "提醒到期失败保留与幂等续测20261217.json"
            out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf8")
            print(json.dumps({"passed": True, "evidence": str(out)}, ensure_ascii=False))


if __name__ == "__main__":
    ReminderDueAcceptance().run()
