"""功能：兼容旧提醒 stdio 启动路径，不承载工具分发或数据库逻辑。
实现：转交服务桥，服务 Worker 使用插件公共 MCP。
注册参数：无；服务地址及鉴权仍由统一服务配置解析。
"""

import sys
from pathlib import Path

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root))
    from microServices.ServiceMcpBridge import ServiceMcpBridge
    ServiceMcpBridge("reminders", root).run_stdio()
