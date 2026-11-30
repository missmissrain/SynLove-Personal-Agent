"""旧 MCP 启动路径，直接转交通用桥接器，供现有本机配置过渡。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

if __name__ == "__main__":
    from microServices.ServiceMcpBridge import ServiceMcpBridge
    ServiceMcpBridge("digest", ROOT).run_stdio()
