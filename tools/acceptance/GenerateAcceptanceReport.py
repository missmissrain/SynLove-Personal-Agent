"""功能：根据逐条验收台账生成当前 update 分支阶段报告。
实现：读取唯一 JSON 台账，按状态聚合条目、证据和未覆盖边界，不修改测试结论。
注册参数：无；报告只反映当前真实证据，不以源码审阅替代真实任务。
"""
import json
from pathlib import Path


class GenerateAcceptanceReport:
    """生成可审阅的全量阶段验收报告。"""

    def run(self):
        """读取台账并写入通过、部分、失败、跳过和未覆盖报告。"""
        root = Path(__file__).resolve().parents[2]
        source = root / "docs" / "证据" / "全量验收逐条台账20261215.json"
        data = json.loads(source.read_text(encoding="utf-8"))
        grouped = {status: [row["id"] for row in data["rows"] if row["status"] == status]
                   for status in ("passed", "partial", "failed", "skipped", "uncovered", "reviewed")}
        report = {"schema": 1, "source": "update-20261130", "status": "incomplete",
                  "counts": data["counts"], "rowsByStatus": grouped,
                  "evidenceRoot": "docs/证据", "mainPolicy": "main只读审阅",
                  "realTaskPolicy": "update逐项真实任务，单元测试仅辅助",
                  "blockingBoundaries": [
                      "ADB设备当前未枚举，安卓GUI/横屏/息屏真机证据缺失",
                      "酷狗匿名上游播放地址HTTP 502，端到端播放未通过",
                      "外部微信/QQ发送和真实模型权重未执行",
                      "KWS→ASR→Core→TTS、主动屏幕和多服务重启闭环仍未齐备"
                  ],
                  "recentEvidence": [
                      "微信iLink入站传输与错误分类实测20261216.json",
                      "Plugins统一MCP注册与安全边界实测20261216.json",
                      "终端管理鉴权与设备边界实测20261216.json",
                      "Update构建基线与配置齐备实测20261216.json",
                      "提醒插件MCP真实增删改查实测20261216.json",
                      "插件业务MCP当前实测20261216.json",
                      "TTS流式首块取消重试实测20261216.json"
                  ]}
        out = root / "docs" / "证据" / "Update全量真实任务阶段报告20261216.json"
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": report["status"], "counts": data["counts"], "report": str(out)}, ensure_ascii=False))


if __name__ == "__main__":
    GenerateAcceptanceReport().run()
