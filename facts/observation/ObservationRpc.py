"""观测工具的 MCP 注册。保留现有工具名，由事实服务仓储处理观测数据。"""

from facts.FactToolRpc import FactToolRpc
from facts.observation.ObservationRepository import ObservationRepository

TOOLS = [
    {"name": "observation_append", "description": "幂等追加一条已脱敏观测记录。",
     "inputSchema": {"type": "object", "required": ["record"], "properties": {"record": {"type": "object"}}}},
    {"name": "observation_recent", "description": "读取最近的观测记录。",
     "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer"}}}},
    {"name": "observation_snapshot", "description": "读取观测数量和最近时间。",
     "inputSchema": {"type": "object"}},
]
handle = FactToolRpc(TOOLS, "observation_", ObservationRepository).handle
