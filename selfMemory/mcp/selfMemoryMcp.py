"""功能：提供自我记忆查询 MCP 入口。

实现：只通过记忆插件的 MemoryClient 查询时间线，不直接打开 Harness 会话文件。
注册参数：记忆服务地址、超时和鉴权由 ServiceCatalog 注入；MEMORY_DAYS 可选，默认 14 天。
"""

import json
import os
import sys
import time
from pathlib import Path

from pluginService.plugins.memory.MemoryClient import MemoryClient

PROJECT_ROOT = Path(__file__).resolve().parents[2]

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

DEFAULT_DAYS = float(os.environ.get("MEMORY_DAYS", "14"))
INJECTED_PREFIXES = (
    "Time sampled while preparing turn",
    "Browser time zone for this request",
    "[Context]",
)

TOOLS = [
    {
        "name": "memory_recent",
        "description": "查看自己最近的对话记录（跨通道，按时间倒序）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "返回多少条，默认 20，最多 100"},
                "days": {"type": "number", "description": "回看最近几天，默认 14"},
                "channel": {"type": "string", "description": "限定通道，不填表示全部"},
            },
        },
    },
    {
        "name": "memory_search",
        "description": "在自己的历史对话里按关键词检索，返回命中的原话与上下文。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "关键词，多个词用空格分隔"},
                "days": {"type": "number", "description": "回看最近几天，默认 14"},
                "limit": {"type": "integer", "description": "最多返回多少条命中，默认 10"},
            },
            "required": ["query"],
        },
    },
]


def log(message):
    """message 为诊断文本；写入 stderr，避免污染 MCP stdout。"""
    sys.stderr.write(f"[self-memory] {message}\n")
    sys.stderr.flush()


def channel_of(item):
    """item 为记忆时间线条目；返回条目记录的通道或 other。"""
    value = item.get("channel") or item.get("source") or item.get("channel_id")
    return str(value).strip() if value else "other"


def collect(days, client=None, root=None):
    """days 为回看天数；root 为所属项目根；通过记忆服务分页读取并返回升序消息。"""
    amount = max(0.0, float(days))
    cutoff = (time.time() - amount * 86400) * 1000
    service = client or MemoryClient(root=root or PROJECT_ROOT)
    messages = []
    for item in service.read_entries(cutoff):
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text or text.startswith(INJECTED_PREFIXES):
            continue
        role = str(item.get("role") or "").strip()
        if role not in ("user", "assistant"):
            continue
        stamp = int(item.get("ts") or 0)
        if stamp < cutoff:
            continue
        messages.append({"time": stamp, "channel": channel_of(item), "role": role,
                         "text": text, "session": str(item.get("session_id") or "")[:40]})
    messages.sort(key=lambda item: item["time"])
    return messages


def format_time(millis):
    """millis 为毫秒时间戳；返回本地聊天时间。"""
    return time.strftime("%m-%d %H:%M", time.localtime(millis / 1000))


def tool_recent(arguments, client=None, root=None):
    """arguments 为 recent 参数；root 为所属项目根；通过记忆服务生成最近消息文本。"""
    limit = max(1, min(int(arguments.get("limit", 20)), 100))
    days = float(arguments.get("days", DEFAULT_DAYS))
    channel = str(arguments.get("channel", "")).strip().lower()
    messages = collect(days, client, root=root)
    if channel:
        messages = [item for item in messages if item["channel"].lower() == channel]
    if not messages:
        return f"最近 {days:g} 天没有找到对话记录。"
    tail = messages[-limit:]
    lines = [f"最近 {len(tail)} 条（共 {len(messages)} 条，回看 {days:g} 天）："]
    for item in tail:
        who = "对方" if item["role"] == "user" else "我"
        lines.append(f"[{format_time(item['time'])}][{item['channel']}] {who}: {item['text'][:200]}")
    return "\n".join(lines)


def tool_search(arguments, client=None, root=None):
    """arguments 为 search 参数；root 为所属项目根；通过记忆服务检索所有关键词。"""
    query = str(arguments.get("query", "")).strip()
    if not query:
        raise ValueError("query 不能为空")
    terms = [term.lower() for term in query.split() if term.strip()]
    limit = max(1, min(int(arguments.get("limit", 10)), 50))
    days = float(arguments.get("days", DEFAULT_DAYS))
    hits = []
    for item in collect(days, client, root=root):
        lowered = item["text"].lower()
        if not all(term in lowered for term in terms):
            continue
        position = lowered.find(terms[0])
        start = max(0, position - 60)
        hits.append((item, item["text"][start:start + 220].replace("\n", " ")))
    if not hits:
        return f"最近 {days:g} 天里没有找到包含「{query}」的记录。"
    lines = [f"找到 {len(hits[-limit:])} 条包含「{query}」的记录（最近 {days:g} 天）："]
    for item, snippet in hits[-limit:]:
        who = "对方" if item["role"] == "user" else "我"
        lines.append(f"[{format_time(item['time'])}][{item['channel']}] {who}: {snippet}")
    return "\n".join(lines)


def handle(message, client=None, root=None):
    """message 为 JSON-RPC 请求；root 为所属项目根；返回 MCP 响应或 None。"""
    method = message.get("method")
    request_id = message.get("id")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": request_id, "result": {
            "protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
            "serverInfo": {"name": "self-memory", "version": "2.0.0"},
        }}
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": request_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = message.get("params") or {}
        name, arguments = params.get("name"), params.get("arguments") or {}
        try:
            if name == "memory_recent":
                text = tool_recent(arguments, client, root=root)
            elif name == "memory_search":
                text = tool_search(arguments, client, root=root)
            else:
                raise ValueError(f"未知工具：{name}")
            return {"jsonrpc": "2.0", "id": request_id,
                    "result": {"content": [{"type": "text", "text": text}]}}
        except Exception as error:  # noqa: BLE001
            return {"jsonrpc": "2.0", "id": request_id,
                    "result": {"content": [{"type": "text", "text": f"查询失败：{type(error).__name__}: {error}"}],
                               "isError": True}}
    return {"jsonrpc": "2.0", "id": request_id,
            "error": {"code": -32601, "message": f"unsupported method: {method}"}}


def main():
    """读取 stdin 的 JSON-RPC 行并输出 MCP 响应。"""
    log("started; memory source=service")
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        response = handle(message, root=PROJECT_ROOT)
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
