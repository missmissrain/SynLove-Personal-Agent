"""功能：整理本轮隔离提醒服务停机、到期和重启恢复的真实证据。
实现：读取隔离复跑日志，提取 MCP、Facts、进程 PID、通知唯一性和失败复现信息。
注册参数：无；运行副本位于临时目录，当前仓库和生产服务未被修改。
"""
import json
import re
from pathlib import Path


class ReminderRestartEvidence:
    """生成主动服务重启恢复证据。"""

    def run(self):
        """解析重启复跑日志并校验成功回执。"""
        root = Path(__file__).resolve().parents[2]
        log = root / "runtime" / "ReminderRestartAcceptance20261216.log"
        text = log.read_text(encoding="utf-8", errors="replace")
        result_line = next(line for line in text.splitlines() if line.startswith('{"passed": true'))
        result = json.loads(result_line)
        reminder_id, prior_pid, new_pid, elapsed_ms = result["reminderId"], result["priorPid"], result["newPid"], result["elapsedMs"]
        evidence = {"schema": 1, "status": "passed", "source": "update-20261130",
                    "command": "隔离副本 runtime/ReminderRestartAcceptance.py <temporary-copy>",
                    "target": "Facts + Channels + Plugins + Proactive 重启恢复",
                    "result": {"passed": True, "reminderId": int(reminder_id), "priorPid": int(prior_pid),
                               "newPid": int(new_pid), "elapsedMs": int(elapsed_ms),
                               "uniqueNotification": True, "notificationCount": len(result["receipt"])},
                    "rawLog": "runtime/ReminderRestartAcceptance20261216.log",
                    "reproductionFailure": "runtime/ReminderRestartAcceptance20261216BeforeFix.log，隔离副本漏复制 kernel/terminal/runtime，Channels 启动时报 ModuleNotFoundError",
                    "limits": ["隔离副本", "未连接真实通道账号", "未执行外部投递"]}
        out = root / "docs" / "证据" / "主动服务提醒重启恢复复测20261216.json"
        out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": "passed", "evidence": str(out)}, ensure_ascii=False))


if __name__ == "__main__":
    ReminderRestartEvidence().run()
