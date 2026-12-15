"""功能：解析原生 Codex CLI 的 JSONL 回合与工具结果。
实现：区分进程退出、回合错误及全部工具调用失败。
注册参数：无。输入为进程输出文本，默认使用文本末尾作为答复兜底。
"""
import json


class CodexRunOutput:
    """共享同步和交互任务的 Codex 回合判定。"""

    @staticmethod
    def parse(raw):
        """raw 为解码后的 CLI 输出；返回答复、会话 ID 和回合错误。"""
        thread, answer = None, ""
        outcome_error = None
        completed_tools = set()
        for line in raw.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get("type") == "turn.failed":
                outcome_error = "Codex 回合执行失败"
            if event.get("type") == "thread.started":
                thread = event.get("thread_id") or thread
            if event.get("type") == "item.completed":
                item = event.get("item") or {}
                if not isinstance(item, dict):
                    continue
                if item.get("type") in ("command_execution", "file_change", "mcp_tool_call"):
                    status = item.get("status")
                    if status in ("completed", "failed"):
                        completed_tools.add(status)
                if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                    answer = item["text"]
        if completed_tools == {"failed"} and outcome_error is None:
            outcome_error = "Codex 的命令、文件修改或 MCP 工具调用均未成功"
        return (answer or raw[-8000:])[-8000:].strip(), thread, outcome_error
