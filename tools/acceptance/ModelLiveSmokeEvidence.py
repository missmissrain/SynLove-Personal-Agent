"""功能：整理本轮真实模型烟测的失败边界证据。
实现：读取 AgentTaskLiveSmoke 的原始输出，记录模型服务目录缺失、错误码和运行环境。
注册参数：无；不读取密钥，不连接外部模型。
"""
import json
from pathlib import Path


class ModelLiveSmokeEvidence:
    """生成外部模型真实协议当前状态证据。"""

    def run(self):
        """解析烟测失败日志并输出明确的未通过结果。"""
        root = Path(__file__).resolve().parents[2]
        log = root / "runtime" / "AgentTaskLiveSmoke20261216.log"
        raw = log.read_text(encoding="utf-8", errors="replace")
        assert "modelhub 缺少服务目录注入地址" in raw
        evidence = {"schema": 1, "status": "failed", "source": "update-20261130",
                    "command": "node tests/AgentTaskLiveSmoke.mjs --live",
                    "target": "Core → ModelHub 本地代理真实模型烟测",
                    "errorType": "MissingServiceCatalogAddress", "errorMessage": "modelhub 缺少服务目录注入地址",
                    "rawLog": "runtime/AgentTaskLiveSmoke20261216.log",
                    "limits": ["当前未启动 ModelHub", "未读取或打印模型凭据"]}
        out = root / "docs" / "证据" / "真实模型烟测服务目录缺失实测20261216.json"
        out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": "failed", "evidence": str(out)}, ensure_ascii=False))


if __name__ == "__main__":
    ModelLiveSmokeEvidence().run()
