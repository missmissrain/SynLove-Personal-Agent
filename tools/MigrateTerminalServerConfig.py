"""功能：显式迁移终端仓库的服务器私有配置。
实现：调用 TerminalServerConfig 校验、备份、搬迁及删除旧副本；输出不含凭据。
注册参数：--root 主仓根、--component 旧终端仓库根、--apply 确认执行。
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from terminalService.TerminalServerConfig import TerminalServerConfig  # noqa: E402


def main():
    """无参数；仅在显式指定两个根目录与 apply 时迁移。"""
    parser = argparse.ArgumentParser(description="迁移 SynLove 服务器终端配置")
    parser.add_argument("--root", required=True, help="个人代理工程根")
    parser.add_argument("--component", required=True, help="旧终端仓库根")
    parser.add_argument("--apply", action="store_true", help="确认迁移私有配置")
    args = parser.parse_args()
    if not args.apply:
        parser.error("执行迁移必须提供 --apply")
    value = TerminalServerConfig(args.root, args.component).migrate()
    print(json.dumps(value, ensure_ascii=False))


if __name__ == "__main__":
    main()
