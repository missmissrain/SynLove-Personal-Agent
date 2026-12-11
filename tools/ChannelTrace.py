"""功能：通过 Channels 服务追踪一条消息的投递链路。
实现：读取 Channels 脱敏 HTTP 追踪接口，按阶段展示事件，不打开通道日志。
注册参数：命令行可传 delivery_id；--tail 默认 4000，允许 1 至 10000 行。
"""
import argparse
import sys
from pathlib import Path

from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.HttpJson import JsonHttpClient, query_path


class ChannelTrace:
    """通道投递链路的命令行视图。"""

    STAGES = {("ingress", "poll.messages"): "① 收到消息",
              ("state", "delivery.received"): "② 登记投递",
              ("state", "delivery.status"): "③ 状态流转",
              ("inbound", "message.inject"): "④ 注入 agent",
              ("outbound", "turn.start"): "⑤ 回合开始",
              ("state", "outbox.enqueued"): "⑥ 回复入队",
              ("outbound", "send.attempt"): "⑦ 尝试发送",
              ("outbound", "send.rejected"): "✗ 被服务端拒绝",
              ("outbound", "outbox.sent"): "✓ 发送成功",
              ("outbound", "send.gave_up"): "✗ 放弃",
              ("outbound", "drain.paused"): "⏸ 整体冷却中"}

    def __init__(self, root):
        """root 为项目根目录；从统一服务目录获取 Channels 地址。"""
        base = ServiceCatalog(root=Path(root)).get_service("channels")["baseURL"]
        self.http = JsonHttpClient(base.removesuffix("/v1"), timeout=60, limit=65536, proxy=False)

    def run(self, delivery_id="", tail=4000):
        """delivery_id 为可选投递 ID，tail 为末尾扫描行数；打印脱敏事件并返回状态码。"""
        if not 1 <= tail <= 10000 or len(delivery_id) > 128:
            print("追踪参数无效")
            return 2
        path = query_path("/v1/probes/trace", {"delivery_id": delivery_id, "limit": tail})
        try:
            result = self.http.request_json("GET", path)
        except (OSError, RuntimeError, ValueError) as error:
            print("通道追踪服务不可用：%s" % type(error).__name__)
            return 1
        if not result.get("available"):
            print("通道探针暂不可用")
            return 1
        target = result.get("target")
        if not target:
            print("日志里没有找到任何投递记录")
            return 1
        print("追踪 delivery_id = %s\n" % target)
        for row in result.get("rows") or []:
            label = self.STAGES.get((row.get("scope"), row.get("event")))
            if label:
                print("  %s  %s  %s" % (row.get("at", "")[11:19], label, row.get("detail") or {}))
        if not result.get("rows"):
            print("  没找到这条投递的事件（可能已被日志轮转；试试 --tail 更大的值）")
        return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="追踪一条消息的完整链路")
    parser.add_argument("delivery_id", nargs="?", default="", help="投递 ID；默认取最近一条")
    parser.add_argument("--tail", type=int, default=4000, help="只扫描日志末尾 N 行")
    args = parser.parse_args()
    sys.exit(ChannelTrace(Path(__file__).resolve().parents[1]).run(args.delivery_id, args.tail))
