"""隔离业务调用入口。参数 service 选择固定MCP模块；stdin单条JSON，stdout只输出协议结果。"""

import contextlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class McpWorker:
    """按固定服务名加载已有实现，不接受客户端指定Python模块或任意命令。"""

    def __init__(self, name):
        """name为白名单服务名；业务实现只在实际调用时加载。"""
        self.name = name

    def handle(self, message):
        """message为MCP JSON-RPC请求；调用已有工具分发，保持原有工具名和参数。"""
        if self.name in ("crawler", "coding", "video"):
            from pluginService.service.PluginServiceApp import PluginServiceApp
            from pluginService.service.mcp.PluginMcp import PluginMcp
            app = PluginServiceApp(ROOT / "pluginService")
            mcp = PluginMcp(app)
            return mcp.handle({"jsonrpc": "2.0", **message}, allowed_plugin=self.name)
        raise ValueError("未登记业务 Worker：" + self.name)


if __name__ == "__main__":
    os.environ["SYNLOVE_SERVICE_WORKER"] = "1"
    message = json.loads(sys.stdin.buffer.readline())
    with contextlib.redirect_stdout(sys.stderr):
        result = McpWorker(sys.argv[1]).handle(message)
    print(json.dumps(result, ensure_ascii=False), flush=True)
