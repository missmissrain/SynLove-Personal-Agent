"""手动触发一次业务调度，复用 Proactive 的调度客户端。
参数 --service 选择 reminders 或 digest，--timeout 覆盖请求超时。
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from proactive.PluginSchedulerService import PluginSchedulerService


def main():
    """解析命令行参数，向配置中的插件提交调度并打印接收状态。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--service", choices=("reminders", "digest"), required=True)
    parser.add_argument("--timeout", type=float, default=60.0)
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout 必须大于零")
    _, value = PluginSchedulerService(ROOT).tick(args.service, timeout=args.timeout)
    print(json.dumps(value, ensure_ascii=False))
    return 0 if value["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
