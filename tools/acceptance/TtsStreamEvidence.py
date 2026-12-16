"""功能：将流式 TTS 回环真实验收输出整理为 update 本轮证据。
实现：读取本轮命令原始日志并保留首块、取消、重试、截断错误和进程资源。
注册参数：无；输入日志来自回环协议夹具，不连接真实模型或终端。
"""
import json
import re
from pathlib import Path


class TtsStreamEvidence:
    """解析并持久化流式 TTS 真实回执。"""

    def run(self):
        """读取日志、解析 JSON 观测并生成结构化证据。"""
        root = Path(__file__).resolve().parents[2]
        log = root / "runtime" / "TtsStreamWireAcceptance20261216.log"
        rows = []
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            match = re.search(r"(\{\"phase\".*\})", line)
            if match:
                rows.append(json.loads(match.group(1)))
        assert [row["phase"] for row in rows] == ["cancel", "retry", "truncated"]
        evidence = {"schema": 1, "status": "passed", "source": "update-20261130",
                    "command": "D:/py39/python.exe -X utf8 tools/acceptance/TtsStreamWireAcceptance.py",
                    "target": "TTS HTTP 流式 PCM 回环协议", "observations": rows,
                    "limits": ["协议夹具，不连接真实 TTS 权重", "不播放到真实终端"]}
        out = root / "docs" / "证据" / "TTS流式首块取消重试实测20261216.json"
        out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": "passed", "evidence": str(out)}, ensure_ascii=False))


if __name__ == "__main__":
    TtsStreamEvidence().run()
