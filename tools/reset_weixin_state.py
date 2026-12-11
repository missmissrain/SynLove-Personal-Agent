"""功能：清理微信链路调试状态，可显式清理长期记忆。
实现：事实账本走 FactsClient；记忆通过插件管理接口清理。
注册参数：--purge-memory 清记忆，--dry-run 只查看，--request-id 供重试复用。"""

import argparse
import sys
from pathlib import Path
from uuid import uuid4
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from facts.FactsClient import FactsClient  # noqa: E402
from pluginService.plugins.memory.MemoryClient import MemoryClient  # noqa: E402


def main(argv: list[str]) -> int:
    """argv 为命令行参数；按选项清理事实账本与记忆仓储。"""
    parser = argparse.ArgumentParser(description="清空微信链路的调试数据")
    parser.add_argument("--purge-memory", action="store_true", help="连长期记忆一起清掉")
    parser.add_argument("--dry-run", action="store_true", help="只显示会删什么")
    parser.add_argument("--request-id", help="记忆清理重试时复用的操作号")
    options = parser.parse_args(argv)

    if options.purge_memory:
        try:
            client = MemoryClient(ROOT)
            stats = client.admin("reset-memory-stats-" + uuid4().hex, "stats")
        except (OSError, RuntimeError, ValueError, KeyError) as error:
            print(f"长期记忆服务检查失败：{error}", file=sys.stderr)
            return 1

    try:
        counts = FactsClient(root=ROOT).maintain_weixin("debug", options.dry_run)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"微信调试数据清理失败：{error}", file=sys.stderr)
        return 1
    print("微信状态：%s" % (counts or "未配置或不存在"))
    if options.dry_run:
        print("试运行，未清理数据")

    if options.purge_memory:
        try:
            if options.dry_run:
                for target in ("timeline", "graph"):
                    print("会清空%s的所属文件：%s" % (target, stats[target]))
            else:
                key = options.request_id or "reset-memory-" + uuid4().hex
                print("记忆清空操作号：%s" % key)
                for target in ("timeline", "graph"):
                    result = client.admin(key + "-" + target, "clear", target)
                    print("已清空%s：%d个所属文件" % (target, result["files"]))
        except (OSError, RuntimeError, ValueError, KeyError) as error:
            print(f"长期记忆清理失败：{error}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
