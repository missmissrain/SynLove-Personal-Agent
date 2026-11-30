"""功能：所有插件共用 MCP 注册、工具调用及技能资源入口。
实现：清单生成目录，JSON Schema 校验参数，调用服务应用层；业务异常返回 isError。
注册参数：app 为 PluginServiceApp；只支持声明的工具，不接受客户端指定模块或文件。
"""
import json
from jsonschema import Draft202012Validator, ValidationError
from pluginService.service.skills.PluginSkills import PluginSkills


class PluginMcp:
    """统一协议层，不包含插件业务实现。"""

    def __init__(self, app):
        """app 为服务应用层；技能与工具共享同一插件启用状态。"""
        self.app, self.skills = app, PluginSkills(app.loader)

    def registrations(self):
        """无参数；校验所有启用插件的工具注册，重复名显式失败。"""
        tools = {}
        for plugin in self.app.loader.enabled():
            for item in plugin.tools:
                if not isinstance(item, dict):
                    raise ValueError("工具声明必须是对象")
                name = item["name"]
                if not isinstance(name, str) or not name or name in tools:
                    raise ValueError("工具名无效或重复：" + str(name))
                if (not isinstance(item.get("action"), str) or not item["action"]
                        or not isinstance(item.get("description"), str)
                        or item.get("resultMode", "json") not in ("json", "mcp")):
                    raise ValueError("工具动作、说明或结果格式无效：" + name)
                Draft202012Validator.check_schema(item["inputSchema"])
                tools[name] = (plugin.name, item["action"], item)
        return tools

    def handle(self, message, allowed_plugin=None):
        """message 为 JSON-RPC；allowed_plugin 可约束旧服务入口只调自身插件。"""
        key = message.get("id") if isinstance(message, dict) else None
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            return self._error(key, -32600, "无效 JSON-RPC 请求")
        if "id" not in message:
            return None
        method, params = message["method"], message.get("params", {})
        if not isinstance(params, dict):
            return self._error(key, -32602, "params 必须是对象")
        try:
            if method == "initialize":
                result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}, "resources": {}},
                          "serverInfo": {"name": "synlove-plugins", "version": "0.2.0"}}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": [{key: item[key] for key in ("name", "description", "inputSchema")}
                                   for owner, action, item in self.registrations().values()
                                   if allowed_plugin is None or owner == allowed_plugin]}
            elif method == "tools/call":
                owner, action, item = self.registrations()[params["name"]]
                if allowed_plugin is not None and owner != allowed_plugin:
                    raise ValueError("此入口不能调用其他插件")
                args = params.get("arguments", {})
                Draft202012Validator(item["inputSchema"]).validate(args)
                try:
                    value = self.app.invoke(owner, action, args)
                    result = {"content": [{"type": "text", "text": value if isinstance(value, str)
                                          else json.dumps(value, ensure_ascii=False)}]}
                    if item.get("resultMode") == "mcp":
                        if not isinstance(value, dict) or not isinstance(value.get("content"), list):
                            raise ValueError("插件没有返回声明的 MCP 结果")
                        result = value
                    if isinstance(value, dict) and value.get("ok") is False:
                        result["isError"] = True
                except Exception as error:
                    result = {"isError": True, "content": [{"type": "text", "text": str(error)}]}
            elif method == "resources/list":
                result = {"resources": self.skills.catalog(allowed_plugin)}
            elif method == "resources/read":
                result = self.skills.read(params["uri"], allowed_plugin)
            else:
                return self._error(key, -32601, "未登记的方法：" + method)
        except (KeyError, ValueError, TypeError, ValidationError) as error:
            return self._error(key, -32602, str(error))
        except Exception as error:
            return self._error(key, -32603, "插件注册或资源读取失败：" + str(error))
        return {"jsonrpc": "2.0", "id": key, "result": result}

    @staticmethod
    def _error(key, code, text):
        """key 为请求 id；code/text 为协议错误码与说明。"""
        return {"jsonrpc": "2.0", "id": key, "error": {"code": code, "message": text}}
