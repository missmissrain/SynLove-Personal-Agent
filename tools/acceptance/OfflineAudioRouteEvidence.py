"""功能：整理本轮音频路由隔离真实任务输出为结构化证据。
实现：读取 OfflineAudioRouteAcceptance 原始日志，保留每次 MCP 输入、路由回执和资源采样。
注册参数：无；设备、Facts、QQ、TTS 和播放端均为隔离夹具。
"""
import json
import re
from pathlib import Path


class OfflineAudioRouteEvidence:
    """生成音频路由回执证据。"""

    def run(self):
        """读取本轮日志并校验离线目标、单次询问和 QQ 显式路由。"""
        root = Path(__file__).resolve().parents[2]
        log = root / "runtime" / "OfflineAudioRouteAcceptance20261216.log"
        rows = []
        setup = None
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            match = re.search(r"(\{\"target\":.*\})", line)
            if match:
                rows.append(json.loads(match.group(1)))
            elif line.startswith('{"setup"'):
                setup = json.loads(line)
        assert len(rows) == 5 and setup is not None
        assert rows[1]["receipt"]["value"]["code"] == "selected_output_unavailable"
        assert rows[2]["receipt"]["value"]["clarification"]["asked"] is False
        assert rows[-1]["receipt"]["value"]["state"] == "textQueued"
        evidence = {"schema": 1, "status": "passed", "source": "update-20261130",
                    "command": "D:/py39/python.exe -X utf8 tools/acceptance/OfflineAudioRouteAcceptance.py",
                    "target": "Terminal MCP → Terminal HTTP → Voice HTTP → Proactive audio route",
                    "observations": rows, "setup": setup,
                    "limits": ["隔离设备事实", "未执行真实 QQ、TTS 权重和物理播放"]}
        out = root / "docs" / "证据" / "音频路由指定设备离线与QQ回退复测20261216.json"
        out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": "passed", "evidence": str(out)}, ensure_ascii=False))


if __name__ == "__main__":
    OfflineAudioRouteEvidence().run()
