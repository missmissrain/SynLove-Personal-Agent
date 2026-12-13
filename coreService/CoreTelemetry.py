"""功能：Core拥有LLM运行探针的读取与聚合，只对外返回统计结果。
实现：在所属服务逐行处理有界日志，保留历史错误分类与工具调用统计，不返回原始正文。
注册参数：root为Core根；hours为1至8760小时，默认72；日志上限400MiB。
"""
import collections
import json
import re
from datetime import datetime, timezone
from pathlib import Path


class CoreTelemetry:
    """Core私有探针的只读统计入口。"""

    def __init__(self, root):
        """root为所属工程根；不接受客户端提供日志路径。"""
        self.path = Path(root) / "runtime/llm-probe.log"

    def snapshot(self, hours=72):
        """hours为回看小时数；返回模型/错误/工具计数，跳过损坏行且不输出日志正文。"""
        if type(hours) is not int or not 1 <= hours <= 8760:
            raise ValueError("Core运行统计时间范围无效")
        models, errors, tools = collections.Counter(), collections.Counter(), collections.Counter()
        if not self.path.is_file() or self.path.stat().st_size > 400 * 1024 * 1024:
            return {"available": False, "models": {}, "errors": {}, "tools": {}}
        cutoff = datetime.now(timezone.utc).timestamp() - hours * 3600
        with self.path.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                    if not isinstance(row, dict) or datetime.fromisoformat(
                            str(row.get("at") or "").replace("Z", "+00:00")).timestamp() < cutoff:
                        continue
                except (ValueError, TypeError):
                    continue
                if row.get("kind") == "request":
                    models[str(row.get("model") or "unknown")] += 1
                elif row.get("kind") == "event" and row.get("type") == "error":
                    detail = str(row.get("error") or "").lower()
                    kind = ("过载/限流" if any(value in detail for value in ("overload", "429", "rate limit"))
                            else "上下文超限" if any(value in detail for value in ("context overflow", "too long"))
                            else "鉴权失败" if any(value in detail for value in ("unauthorized", "401", "403"))
                            else "超时" if any(value in detail for value in ("timeout", "timed out")) else "其他")
                    errors[kind] += 1
                elif row.get("kind") == "event" and row.get("type") == "toolcall_end":
                    detail, name = row.get("detail"), ""
                    if isinstance(detail, str):
                        match = re.search(r'"toolCall"\s*:\s*\{[^}]*?"name"\s*:\s*"([^"]+)"', detail)
                        if match:
                            name = match.group(1)
                    elif isinstance(detail, dict) and isinstance(detail.get("toolCall"), dict):
                        name = str(detail["toolCall"].get("name") or "")
                    tools[name or "unknown"] += 1
        return {"available": True, "models": dict(models), "errors": dict(errors), "tools": dict(tools)}
