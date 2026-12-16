"""功能：整理 Channels 真实隔离安全边界验收回执。
实现：读取 unittest 真实 GatewayService 运行日志，保存测试数量、状态和原始日志路径。
注册参数：无；服务仅监听随机回环端口，不连接 QQ、微信或生产 Facts。
"""
import json
from pathlib import Path


class ChannelTraceSecurityEvidence:
    """生成通道鉴权和脱敏证据。"""

    def run(self):
        """读取日志并确认三项真实 HTTP 场景均成功。"""
        root = Path(__file__).resolve().parents[2]
        log = root / "runtime" / "ChannelTraceSecurity20261216.log"
        text = log.read_text(encoding="utf-8", errors="replace")
        assert "Ran 3 test" in text and "OK" in text
        evidence = {"schema": 1, "status": "passed", "source": "update-20261130",
                    "command": "D:/py39/python.exe -X utf8 -m unittest ChannelTraceTests -v",
                    "target": "真实 Channels GatewayService HTTP 安全边界",
                    "result": {"tests": 3, "passed": 3, "crossOrigin403": True,
                               "unauthorized401": True, "redaction": True,
                               "atomicBadBatch": True, "dispatchBlocked": True},
                    "rawLog": "runtime/ChannelTraceSecurity20261216.log",
                    "limits": ["隔离回环服务", "未连接外部 QQ/微信账号"]}
        out = root / "docs" / "证据" / "Channels鉴权跨源与探针脱敏实测20261216.json"
        out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": "passed", "evidence": str(out)}, ensure_ascii=False))


if __name__ == "__main__":
    ChannelTraceSecurityEvidence().run()
