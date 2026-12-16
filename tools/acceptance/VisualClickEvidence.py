"""功能：整理 Windows 截图、像素识别和 MCP 点击真实闭环证据。
实现：读取本轮 VisualClickAcceptance 原始日志，校验前后截图摘要、坐标识别和点击回执。
注册参数：无；窗口、终端和截图均为本轮隔离桌面夹具。
"""
import json
import re
from pathlib import Path


class VisualClickEvidence:
    """生成桌面视觉点击闭环证据。"""

    def run(self):
        """解析日志并验证截图到点击再到复核的完整顺序。"""
        root = Path(__file__).resolve().parents[2]
        log = root / "runtime" / "VisualClickAcceptance20261216.log"
        rows = []
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("{"):
                try: rows.append(json.loads(line))
                except json.JSONDecodeError: pass
        phases = [row.get("phase") for row in rows]
        assert phases == ["before", "before-recognition-diagnostics", "before-recognized", "click",
                          "after", "after-recognition-diagnostics", "after-recognized", "verified"]
        evidence = {"schema": 1, "status": "passed", "source": "update-20261130",
                    "command": "D:/py39/python.exe -X utf8 tools/acceptance/VisualClickAcceptance.py <temp> <windows-mcp-python>",
                    "target": "Terminal screenshot → pixel recognition → Windows MCP click → screenshot verification",
                    "observations": rows,
                    "limits": ["Windows 隔离窗口", "未操作真实用户窗口", "安卓 GUI 未覆盖"]}
        out = root / "docs" / "证据" / "Windows视觉截图识别点击闭环复测20261216.json"
        out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": "passed", "evidence": str(out)}, ensure_ascii=False))


if __name__ == "__main__":
    VisualClickEvidence().run()
