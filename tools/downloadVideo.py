"""功能：通过统一视频插件下载媒体并保存到本机指定目录。
实现：调用 video_download MCP 工具，按附件 ID 流式领取结果；不启动独立下载服务。
注册参数：url 为公开媒体地址；--audio 转 MP3，--out 默认 runtime/downloads，--max-seconds 默认 0。
"""

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kernel.registry.ServiceCatalog import ServiceCatalog  # noqa: E402
from kernel.transport.BinaryHttpClient import BinaryHttpClient  # noqa: E402
from kernel.transport.McpHttpClient import McpHttpClient  # noqa: E402


def main(argv=None):
    """argv 为命令行参数；请求插件 MCP，按受控附件名流式保存，返回退出码。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("--audio", action="store_true", help="只下音频并转 MP3")
    parser.add_argument("--out", default=str(ROOT / "runtime" / "downloads"))
    parser.add_argument("--max-seconds", type=int, default=0, help="只下载前 N 秒")
    parser.add_argument("--idle-seconds", type=int, default=120,
                        help="兼容旧命令行参数；视频插件由统一服务管理")
    args = parser.parse_args(argv)
    cfg = ServiceCatalog(root=ROOT).get_service("plugins")
    base = str(cfg["baseURL"]).rstrip("/")
    token = os.environ.get(str(cfg.get("apiKeyEnv") or ""), "")
    client = McpHttpClient(base + "/mcp", token=token, timeout=3600)
    started = time.monotonic()
    result = client.call_tool("video_download", {
        "url": args.url, "audioOnly": args.audio, "maxSeconds": args.max_seconds})
    if result.get("isError"):
        raise RuntimeError(str((result.get("content") or [{}])[0].get("text") or "视频下载失败"))
    content = result.get("content") or []
    if not content or content[0].get("type") != "text":
        raise RuntimeError("视频插件未返回附件清单")
    values = json.loads(content[0]["text"])
    files = values.get("files") if isinstance(values, dict) else None
    if not isinstance(files, list) or not files:
        raise RuntimeError("视频插件返回的附件清单为空")
    destination = Path(args.out).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    transfer = BinaryHttpClient(base, timeout=3600,
                                headers={"Authorization": "Bearer " + token} if token else {})
    for item in files:
        name = str(item.get("name") or "")
        if not name or Path(name).name != name or name in (".", ".."):
            raise ValueError("插件返回了非法文件名")
        key = str(item.get("id") or "")
        if re.fullmatch(r"[a-f0-9]{32}(?:\.[a-zA-Z0-9]{1,10})?", key) is None:
            raise ValueError("插件返回了非法附件 ID")
        target = destination / name
        pending = destination / (name + ".part")
        chunks, _, close = transfer.request_stream("/v1/files/" + key,
                                                    limit=256 * 1024 * 1024)
        try:
            with pending.open("wb") as output:
                for chunk in chunks:
                    output.write(chunk)
            pending.replace(target)
        except BaseException:
            pending.unlink(missing_ok=True)
            raise
        finally:
            close()
        print(f"{target}  ({target.stat().st_size / 1024 / 1024:.2f} MB)")
    print(f"用时 {time.monotonic() - started:.1f}s")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print("下载失败：" + str(error), file=sys.stderr)
        raise SystemExit(1)
