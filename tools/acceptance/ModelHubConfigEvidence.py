"""功能：整理临时 ModelHub 完整脱敏模型目录和故障转移回执。
实现：读取本轮四个 HTTP 接口的真实回执，校验代理路径不泄露上游密钥。
注册参数：无；只使用示例模型配置，不连接外部模型。
"""
import json
from pathlib import Path


class ModelHubConfigEvidence:
    """生成 ModelHub 配置接口真实证据。"""

    def run(self):
        """读取接口回执并验证目录、代理协议和故障转移。"""
        root = Path(__file__).resolve().parents[2]
        rows = json.loads((root / "runtime" / "ModelHubAcceptanceRows2.json").read_text(encoding="utf-8"))
        assert all(row["status"] == 200 for row in rows)
        bootstrap = rows[2]["receipt"]
        assert bootstrap["modelProxyProtocol"] == 1
        assert all(item["baseURL"].startswith("/_model/") for item in bootstrap["providers"].values())
        assert all("apiKey" not in item for item in bootstrap["providers"].values())
        evidence = {"schema": 1, "status": "partial", "source": "update-20261130",
                    "command": "D:/py39/python.exe backend-service/modelHub/runModelHub.py --config <temporary-migrated-config>",
                    "target": "ModelHub 配置目录、代理元数据和 failover",
                    "observations": rows,
                    "result": {"health": True, "models": True, "harnessBootstrap": True, "failover": True,
                               "credentialsRedacted": True},
                    "limits": ["示例配置没有有效外部模型凭据", "未执行真实 LLM Responses 请求"]}
        out = root / "docs" / "证据" / "ModelHub脱敏目录代理协议与故障转移实测20261216.json"
        out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": "partial", "evidence": str(out)}, ensure_ascii=False))


if __name__ == "__main__":
    ModelHubConfigEvidence().run()
