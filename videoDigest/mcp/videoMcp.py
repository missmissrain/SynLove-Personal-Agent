"""兼容旧视频 MCP 脚本路径，使用统一业务 MCP 桥接，默认读取项目服务配置。"""
from pathlib import Path
import sys

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root))
    from microServices.ServiceMcpBridge import ServiceMcpBridge
    ServiceMcpBridge("video", root).run_stdio()
