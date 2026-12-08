"""向本机调试注入口发一条消息（开发/回归用，不需要真手机发微信）。

默认读取 `ServiceCatalog.channels.weixinAdminURL`，命令行端口可用于隔离回归。
消息会**走完整入站管线**：delivery 登记 → 协调器 → agent → outbox → 微信。

用法：
    python tools/inject.py "10分钟后提醒我：检查备份"
    python tools/inject.py --port 3081 "你好"
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kernel.transport.HttpJson import JsonHttpClient
from kernel.registry.ServiceCatalog import ServiceCatalog


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="向欣爱的调试注入口发送一条测试消息")
    parser.add_argument("text", help="要注入的消息正文")
    parser.add_argument("--port", type=int, help="隔离回归时覆盖注入口端口")
    parser.add_argument("--user", help="指定收件人 user_id；默认用最近一次入站的用户")
    options = parser.parse_args(argv)

    body = {"text": options.text}
    if options.user:
        body["user_id"] = options.user
    try:
        if options.port:
            base = "http://127.0.0.1:%d" % options.port
        else:
            catalog = ServiceCatalog(root=ROOT, voice_path=ROOT / "config" / "voiceConfig.json")
            base = str(catalog.get_service("channels").get("weixinAdminURL") or "").rstrip("/")
            if not base:
                raise ValueError("channels.weixinAdminURL 未登记")
        value = JsonHttpClient(base, timeout=30,
                               limit=2 * 1024 * 1024).request_json("POST", "/inject", body)
        print("inject ->", json.dumps(value, ensure_ascii=False)[:300])
    except Exception as error:  # 注入口没开时给一句人话
        print("注入失败：%r" % (error,))
        print("提示：确认 Channels 注入口已登记且链路在运行。")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
