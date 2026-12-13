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
from datetime import datetime, timezone
from pathlib import Path

from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.HttpJson import JsonHttpClient
from kernel.transport.ServiceTransport import ServiceTransport


class RuntimeTelemetry:
    """经Core和Channels所属HTTP聚合运行监测摘要。"""

    def __init__(self, root: str | Path, hours: int = 72) -> None:
        """root 为项目根目录；hours 为回看小时数。"""
        self.root = Path(root)
        self.hours = max(1, int(hours))

    def _core_summary(self):
        """无参数；通过Core所属HTTP读取LLM聚合统计，调用方不打开Core日志。"""
        try:
            config = ServiceCatalog(root=self.root).get_service("core")
            reply = json.loads(ServiceTransport(config).request("GET", "/core/telemetry?hours=" + str(self.hours), limit=2 * 1024 * 1024))
            value = reply.get("value")
            if (reply.get("ok") is not True or reply.get("service") != "core" or reply.get("protocol") != 1
                    or not isinstance(value, dict)):
                raise ValueError("Core统计协议无效")
            for name in ("models", "errors", "tools"):
                if not isinstance(value.get(name), dict) or any(not isinstance(key, str)
                        or type(count) is not int or count < 0 for key, count in value[name].items()):
                    raise ValueError("Core统计字段无效")
            return value
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
            self.core_error = type(error).__name__
            return {"models": {}, "errors": {}, "tools": {}}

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
        self.core_error = None
        core = self._core_summary()
        models = collections.Counter(core["models"])
        errors = collections.Counter(core["errors"])
        tools = collections.Counter(core["tools"])

        channel = self._channel_summary()
        switches = int(channel.get("switches") or 0)
        notices = int(channel.get("noticeTasks") or 0)
        if channel.get("agentErrors"):
            errors["代理错误"] += int(channel["agentErrors"])

        if not models and not errors and not tools and not switches and not notices:
            return "；".join(value for value in (
                "Core运行探针暂不可用（%s）" % self.core_error if self.core_error else "",
                "通道探针暂不可用（%s）" % self.channel_error if self.channel_error else "") if value)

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
        if self.core_error:
            parts.append("- Core运行探针暂不可用（%s）" % self.core_error)
        if self.channel_error:
            parts.append("- 通道探针暂不可用（%s）" % self.channel_error)
        parts.append("（据此优先复盘：反复失败的工具调用、频繁切换的模型、通知与上下文相关故障。）")
        return "\n".join(parts)
