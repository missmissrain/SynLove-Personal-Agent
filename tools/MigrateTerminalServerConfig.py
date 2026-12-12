"""功能：显式迁移终端仓库的服务器私有配置。
实现：调用 TerminalServerConfig 校验、备份、搬迁及删除旧副本；输出不含凭据。
注册参数：--root 主仓根、--component 旧终端仓库根、--apply 确认执行；--local-media 迁移本机播放器设置；--outbound-entry 和 --outbound-config 登记出站节点。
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
    parser.add_argument("--component", help="旧终端仓库根")
    parser.add_argument("--apply", action="store_true", help="确认迁移私有配置")
    parser.add_argument("--local-media", action="store_true", help="迁移旧设备配置中的服务器本机播放器设置")
    parser.add_argument("--outbound-entry", help="业务出站节点启动脚本绝对路径")
    parser.add_argument("--outbound-config", help="业务出站节点私有配置绝对路径")
    args = parser.parse_args()
    if not args.apply:
        parser.error("执行迁移必须提供 --apply")
    if bool(args.outbound_entry) != bool(args.outbound_config):
        parser.error("业务出站节点入口与配置须同时指定")
    if args.outbound_entry and args.local_media:
        parser.error("业务出站节点与本机媒体迁移须分别执行")
    if not args.outbound_entry and not args.component:
        parser.error("旧配置迁移须指定 --component")
    store = TerminalServerConfig(args.root, args.component)
    value = (store.configure_outbound_node(args.outbound_entry, args.outbound_config)
             if args.outbound_entry else store.migrate_local_media() if args.local_media else store.migrate())
    print(json.dumps(value, ensure_ascii=False))


if __name__ == "__main__":
    main()
