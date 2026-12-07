"""功能：查看微信队列、投递、消费者租约及长期记忆规模。
实现：只调用状态与记忆服务接口。注册参数：无；使用当前服务登记。
"""

import json
import sys
import time
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kernel.transport.ServiceTransport import ServiceTransport
from pluginService.plugins.memory.MemoryClient import MemoryClient
from kernel.registry.ServiceCatalog import ServiceCatalog


def human_time(ms):
    """ms 为毫秒时间戳；以本机时间展示，空值显示横线。"""
    return "—" if not ms else time.strftime("%m-%d %H:%M:%S", time.localtime(ms / 1000))


def main():
    """无参数；打印只读诊断。任一服务失败时返回非零退出码。"""
    try:
        registry = ServiceCatalog()
        client = ServiceTransport(registry.get_service("state"))
        state = json.loads(client.request("GET", "/state/status"))
    except Exception as error:
        print("微信状态服务不可用：" + type(error).__name__)
        return 1
    print("schema 版本：", state["schemaVersion"] or "?")
    print("\n=== 发送队列 ===")
    for row in state["queue"]:
        print("  %-18s %-10s %d" % (row["status"], row["kind"], row["n"]))
    if not state["queue"]:
        print("  （空）")
    print("\n=== 待发送明细（最多 10 条）===")
    for row in state["recent"]:
        print("  seq=%-4s %-16s turn=%-5s attempt=%-2s %s" % (
            row["sequence"], row["status"], row["turn"], row["attempt"],
            "有错误记录" if row["has_error"] else ""))
    print("\n=== 投递 ===")
    for status, count in sorted(state["delivery"].items(), key=lambda item: -item[1]):
        print("  %-18s %d" % (status, count))
    if state["latestDelivery"]:
        row = state["latestDelivery"]
        print("  最近一条：", row["status"], human_time(row["received_at"]))
    print("\n=== 消费者租约 ===")
    lease = state["lease"]
    if lease:
        print("  owner=%s pid=%s 心跳=%s" %
              (lease["owner_id"], lease["pid"], human_time(lease["heartbeat_at"])))
    else:
        print("  （没有租约）")
    print("\n=== 长期记忆 ===")
    try:
        memory = MemoryClient(registry.get_service("memory"))
        days = memory.call("memory_days", {"limit": 100})["days"]
        graph = memory.call("graph_snapshot", {})
        print("  最近 %d 天 / %d 条记录（最近 %s）" %
              (len(days), sum(row["entries"] for row in days), days[0]["date"] if days else "—"))
        print("  知识图谱：%d 个节点 / %d 条关系" % (len(graph["nodes"]), len(graph["edges"])))
    except Exception as error:
        print("记忆服务不可用：" + type(error).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
