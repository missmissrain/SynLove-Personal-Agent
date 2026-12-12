"""功能：把安卓安装包经中继推送到手机并触发缓存安装（命令行入口）。

实现：只解析参数，真实逻辑在 terminalService.OtaUpdater；默认目标设备 sonyXperia5III，
     默认安装包为部署根 data/apk/app-debug.apk。
注册参数：--device 设备 ID；--apk 包路径；--no-install 只推送不安装。
"""

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from terminalService.OtaUpdater import OtaUpdater  # noqa: E402


def main():
    """无参数；解析命令行并执行推送/安装，返回进程退出码。"""
    parser = argparse.ArgumentParser(description="把安卓安装包经中继直推到终端")
    parser.add_argument("--device", default="sonyXperia5III")
    parser.add_argument("--apk", default=os.path.join(os.path.dirname(ROOT), "data", "apk",
                                                      "app-debug.apk"))
    parser.add_argument("--no-install", action="store_true")
    args = parser.parse_args()
    updater = OtaUpdater(args.device, args.apk, root=ROOT)
    size, digest, seconds = updater.push()
    print(json.dumps({"pushed": size, "sha256": digest, "seconds": seconds}, ensure_ascii=False))
    if args.no_install:
        return 0
    print(json.dumps(updater.install_cached(digest), ensure_ascii=False)[:400])
    return 0


if __name__ == "__main__":
    sys.exit(main())
