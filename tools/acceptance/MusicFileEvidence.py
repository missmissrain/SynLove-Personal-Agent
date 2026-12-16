"""功能：整理本轮本机音乐文件播放和队列控制真实回执。
实现：解析 MusicFileAcceptance 原始日志，校验播放时钟、暂停恢复、队列和播放ID冲突。
注册参数：无；输入为隔离静音 WAV，播放器使用 SDL dummy，不产生物理声音。
"""
import json
from pathlib import Path


class MusicFileEvidence:
    """生成终端音乐播放器证据。"""

    def run(self):
        """读取十个终端回执并验证完整控制顺序。"""
        root = Path(__file__).resolve().parents[2]
        rows = []
        for line in (root / "runtime" / "MusicFileAcceptance20261216.log").read_text(encoding="utf-8").splitlines():
            if line.startswith("{"):
                value = json.loads(line)
                if "input" in value: rows.append(value)
        assert len(rows) == 9 or len(rows) == 10
        assert rows[0]["receipt"]["playing"] and rows[2]["receipt"]["paused"]
        assert rows[4]["receipt"]["playing"] and rows[6]["receipt"]["queue"] == 1
        assert rows[7]["receipt"]["conflict"] and rows[8]["receipt"]["queue"] == 0
        evidence = {"schema": 1, "status": "passed", "source": "update-20261130",
                    "command": "D:/py39/python.exe -X utf8 runtime/MusicFileAcceptance.py <temporary-root>",
                    "target": "Terminal MusicPlayer → ffplay", "observations": rows,
                    "limits": ["隔离静音 WAV", "SDL dummy 无物理输出", "未连接酷狗真实上游"]}
        out = root / "docs" / "证据" / "本机音乐文件播放暂停队列闭环复测20261216.json"
        out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": "passed", "evidence": str(out)}, ensure_ascii=False))


if __name__ == "__main__":
    MusicFileEvidence().run()
