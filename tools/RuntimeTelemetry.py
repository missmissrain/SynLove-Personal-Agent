"""运行监测摘要：把 LLM 探针与 Channels 接口里的模型、工具、通知数据压缩成中文摘要。

职责：
- 统计回看窗口内各模型的请求次数、错误类型、模型切换次数；
- 统计工具调用次数（按工具名排序），以及任务通知的延迟/失败次数；
- 输出一段可直接拼进提示词的文本（不超过约 1200 字）。

注册参数：
- root：项目根目录（默认按本文件位置推断）；
- hours：回看小时数，默认 72。
"""

from __future__ import annotations

import collections
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.HttpJson import JsonHttpClient


class RuntimeTelemetry:
    """读取 LLM 探针与 Channels 证据并生成运行监测摘要。"""

    def __init__(self, root: str | Path, hours: int = 72) -> None:
        """root 为项目根目录；hours 为回看小时数。"""
        self.root = Path(root)
        self.hours = max(1, int(hours))

    def _lines(self, path: Path):
        """path 为 LLM 探针路径；逐行读取，文件不存在或过大时跳过。"""
        if not path.is_file() or path.stat().st_size > 400 * 1024 * 1024:
            return
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(obj, dict):
                    continue
                try:
                    at = datetime.fromisoformat(str(obj.get("at") or "").replace("Z", "+00:00")).timestamp()
                except ValueError:
                    continue
                if at < self.cutoff:
                    continue
                yield obj

    def _channel_summary(self):
        """无参数；请 Channels 按完整回看窗口汇总事件，不传输通道原始日志。"""
        try:
            base = ServiceCatalog(root=self.root).get_service("channels")["baseURL"].rstrip("/")
            reply = JsonHttpClient(base.removesuffix("/v1"), timeout=60, limit=65536,
                                   proxy=False).request_json("GET", "/v1/probes/summary?since=" + str(self.cutoff))
            self.channel_error = reply.get("reason") or None
            return reply if reply.get("available") is True else {}
        except (OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
            self.channel_error = type(error).__name__
            return {}

    def build(self) -> str:
        """生成摘要文本；没有任何数据时返回空字符串。"""
        self.cutoff = datetime.now(timezone.utc).timestamp() - self.hours * 3600
        self.channel_error = None
        models = collections.Counter()
        errors = collections.Counter()
        tools = collections.Counter()

        for obj in self._lines(self.root / "runtime" / "llm-probe.log"):
            if obj.get("kind") == "request":
                model = str(obj.get("model") or "unknown")
                models[model] += 1
            elif obj.get("kind") == "event":
                if obj.get("type") == "error":
                    detail = str(obj.get("error") or "").lower()
                    if "overload" in detail or "429" in detail or "rate limit" in detail:
                        errors["过载/限流"] += 1
                    elif "context overflow" in detail or "too long" in detail:
                        errors["上下文超限"] += 1
                    elif "unauthorized" in detail or "401" in detail or "403" in detail:
                        errors["鉴权失败"] += 1
                    elif "timeout" in detail or "timed out" in detail:
                        errors["超时"] += 1
                    else:
                        errors["其他"] += 1
                elif obj.get("type") == "toolcall_end":
                    detail = obj.get("detail")
                    name = ""
                    if isinstance(detail, str):
                        match = re.search(r'"toolCall"\s*:\s*\{[^}]*?"name"\s*:\s*"([^"]+)"', detail)
                        if match:
                            name = match.group(1)
                    elif isinstance(detail, dict):
                        name = str((detail.get("toolCall") or {}).get("name") or "")
                    tools[name or "unknown"] += 1

        channel = self._channel_summary()
        switches = int(channel.get("switches") or 0)
        notices = int(channel.get("noticeTasks") or 0)
        if channel.get("agentErrors"):
            errors["代理错误"] += int(channel["agentErrors"])

        if not models and not errors and not tools and not switches and not notices:
            return ("通道探针暂不可用（%s）" % self.channel_error) if self.channel_error else ""

        parts = [f"运行监测（近 {self.hours} 小时）："]
        parts.append(
            "- 模型请求 %d 次：%s" % (
                sum(models.values()),
                "、".join("%s %d" % (name, count) for name, count in models.most_common(4)) or "无",
            )
        )
        if errors:
            parts.append(
                "- 模型/代理错误 %d 次：%s" % (
                    sum(errors.values()),
                    "、".join("%s %d" % (name, count) for name, count in errors.most_common(5)),
                )
            )
        if switches:
            parts.append(f"- 模型自动切换 {switches} 次")
        if tools:
            parts.append(
                "- 工具调用 %d 次，最多：%s" % (
                    sum(tools.values()),
                    "、".join("%s %d" % (name, count) for name, count in tools.most_common(5)),
                )
            )
        if notices:
            parts.append("- 任务通知异常涉及 %d 个任务" % notices)
        if self.channel_error:
            parts.append("- 通道探针暂不可用（%s）" % self.channel_error)
        parts.append("（据此优先复盘：反复失败的工具调用、频繁切换的模型、通知与上下文相关故障。）")
        return "\n".join(parts)
