"""功能：记录临时 ModelHub 启动、GPU 健康和模型配置缺失回执。
实现：读取本轮 ModelHub HTTP 观测，保留服务状态、GPU/RAM 资源和配置接口错误。
注册参数：无；旧 cloud.providers 仅在临时配置副本中移除，生产配置未修改。
"""
import json
from pathlib import Path


class ModelHubStartupEvidence:
    """生成 ModelHub 本轮真实启动证据。"""

    def run(self):
        """读取回执并生成部分通过证据。"""
        root = Path(__file__).resolve().parents[2]
        rows = json.loads((root / "runtime" / "ModelHubAcceptanceRows.json").read_text(encoding="utf-8"))
        assert rows[0]["status"] == 200 and rows[0]["receipt"]["ok"]
        assert rows[2]["status"] == 503
        evidence = {"schema": 1, "status": "partial", "source": "update-20261130",
                    "command": "D:/py39/python.exe backend-service/modelHub/runModelHub.py --config <temporary-migrated-config>",
                    "target": "ModelHub loopback → GPU health/config APIs", "observations": rows,
                    "startupMigration": "临时配置移除旧 cloud.providers 后启动，生产配置未修改",
                    "limits": ["modelConfig.json 不在临时 ModelHub 根目录，配置接口503", "未执行真实 LLM Responses 请求"]}
        out = root / "docs" / "证据" / "ModelHub临时启动GPU健康与配置缺失实测20261216.json"
        out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": "partial", "evidence": str(out)}, ensure_ascii=False))


if __name__ == "__main__":
    ModelHubStartupEvidence().run()
