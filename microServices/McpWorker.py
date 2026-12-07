"""隔离业务调用入口。参数 service 选择固定MCP模块；stdin单条JSON，stdout只输出协议结果。"""

import contextlib
import importlib.util
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class McpWorker:
    """按固定服务名加载已有实现，不接受客户端指定Python模块或任意命令。"""

    MODULES = {
        "history": "selfMemory/mcp/selfMemoryMcp.py",
        "state": "state/stateService.py",
        "qqstate": "qqState/qqStateService.py",
    }
    NEWS_ALIASES = {"digest_schedule": "news_schedule", "digest_run": "news_run"}

    def __init__(self, name):
        """name为白名单服务名；业务实现只在实际调用时加载。"""
        self.name = name

    def handle(self, message):
        """message为MCP JSON-RPC请求；调用已有工具分发，保持原有工具名和参数。"""
        if self.name == "reminders" and message.get("method") == "service/tick":
            from pluginService.plugins.reminders.ReminderTick import ReminderTick
            return {"jsonrpc": "2.0", "id": message.get("id"),
                    "result": {"fired": ReminderTick(ROOT).fire_due()}}
        if self.name in ("crawler", "reminders", "coding", "news", "digest", "video", "memory"):
            from pluginService.service.PluginServiceApp import PluginServiceApp
            from pluginService.service.mcp.PluginMcp import PluginMcp
            app = PluginServiceApp(ROOT / "pluginService")
            if self.name == 'memory' and message.get('method') in ('service/admin', 'service/snapshot'):
                args = {'action': 'overview'} if message['method'] == 'service/snapshot' else message.get('params')
                return {'jsonrpc': '2.0', 'id': message.get('id'), 'result': app.invoke('memory', 'admin', args)}
            if message.get("method") == "service/snapshot" and self.name in ("reminders", "digest"):
                plugin = "news" if self.name == "digest" else self.name
                return {"jsonrpc": "2.0", "id": message.get("id"), "result": app.invoke(plugin, "snapshot", {})}
            mcp = PluginMcp(app)
            if self.name == "digest":
                return self._handle_digest(mcp, message)
            return mcp.handle({"jsonrpc": "2.0", **message}, allowed_plugin=self.name)
        spec = importlib.util.spec_from_file_location("synlove_worker_" + self.name,
                                                     ROOT / self.MODULES[self.name])
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module.handle(message)

    def _handle_digest(self, mcp, message):
        """mcp 为插件协议层；message 为旧端点请求，沿用已发布的 digest 工具名。"""
        request = {"jsonrpc": "2.0", **message}
        params = request.get("params")
        if request.get("method") == "tools/call" and isinstance(params, dict):
            name = params.get("name")
            if isinstance(name, str) and name in self.NEWS_ALIASES:
                request["params"] = {**params, "name": self.NEWS_ALIASES[name]}
        response = mcp.handle(request, allowed_plugin="news")
        if request.get("method") == "tools/list" and response and "result" in response:
            aliases = {name: alias for alias, name in self.NEWS_ALIASES.items()}
            for tool in response["result"]["tools"]:
                tool["name"] = aliases.get(tool["name"], tool["name"])
        return response


if __name__ == "__main__":
    os.environ["SYNLOVE_SERVICE_WORKER"] = "1"
    message = json.loads(sys.stdin.buffer.readline())
    with contextlib.redirect_stdout(sys.stderr):
        result = McpWorker(sys.argv[1]).handle(message)
    print(json.dumps(result, ensure_ascii=False), flush=True)
