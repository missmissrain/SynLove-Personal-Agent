"""功能：保留旧酷狗 stdio 脚本路径，工具发现和执行走常驻插件服务。
注册参数：使用项目 config/plugins.json 的端口，默认 8830，只连接本机。
"""

import json
import sys
from pathlib import Path


def main(root):
    """root 为项目根；转发酷狗工具协议请求，保留其他插件的隔离。"""
    from kernel.transport.HttpJson import JsonHttpClient

    config = root / "config/plugins.json"
    settings = json.loads(config.read_text(encoding="utf-8-sig")) if config.is_file() else {}
    client = JsonHttpClient("http://127.0.0.1:" + str(int(settings.get("port") or 8830)), token=None, timeout=280)
    for line in sys.stdin:
        request = None
        try:
            request = json.loads(line)
            if not isinstance(request, dict) or "id" not in request:
                continue
            method = request.get("method")
            if method == "tools/call" and not str((request.get("params") or {}).get("name")).startswith("kugou_"):
                raise ValueError("未登记的酷狗工具")
            reply = client.request_json("POST", "/mcp", request)
            if method == "tools/list" and "result" in reply:
                tools = reply["result"]["tools"]
                reply["result"]["tools"] = [tool for tool in tools if tool["name"].startswith("kugou_")]
        except (ValueError, TypeError, AttributeError, OSError, RuntimeError) as error:
            key = request.get("id") if isinstance(request, dict) else None
            reply = {"jsonrpc": "2.0", "id": key,
                     "error": {"code": -32603, "message": "酷狗请求失败：" + str(error)}}
        print(json.dumps(reply, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    project = Path(__file__).resolve().parents[4]
    sys.path.insert(0, str(project))
    main(project)
