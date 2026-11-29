"""功能：把新版本 APK 经中继直推到安卓终端缓存并触发安装，不依赖公网端口。

参数：device 目标设备；apk 安装包路径；--no-install 只推送不触发安装。
默认安装包取 data/apk/app-debug.apk，目标缓存路径固定 cache/update.apk。
"""

import argparse
import hashlib
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(os.path.dirname(ROOT), "terminal-pc"))


class AndroidUpdatePusher:
    """经文件流推送安装包，并调用终端自带的缓存安装动作。"""

    def __init__(self, device, apk, install=True):
        """device 为目标设备，apk 为安装包，install 控制是否触发安装。"""
        from maintenance.CodexDispatcher import CodexDispatcher
        from terminalConnection.client.TerminalApiClient import TerminalApiClient

        self.device = device
        self.apk = apk
        self.install = install
        config = json.loads(open(os.path.join(ROOT, "config", "nightlyMaintenance.json"),
                                 encoding="utf-8-sig").read())
        self.dispatcher = CodexDispatcher(ROOT, config.get("execution") or {})
        self.client = TerminalApiClient(os.path.join(ROOT, "config", "terminalConnection.json"))

    def push(self):
        """无参数；上传安装包到 cache/update.apk 并返回 (字节数, 摘要, 秒数)。"""
        digest = hashlib.sha256(open(self.apk, "rb").read()).hexdigest()
        size = os.path.getsize(self.apk)
        started = time.time()
        self.dispatcher.upload_file(self.device, self.apk, "cache/update.apk")
        return size, digest, round(time.time() - started, 1)

    def install_cached(self, digest):
        """digest 为安装包摘要；调用 update install useCache，返回回执。"""
        return self.client.execute_command(self.device, {
            "type": "update", "action": "install", "useCache": True, "sha256": digest},
            wait_seconds=180)

    def open_installer(self):
        """无参数；让终端执行 am start 打开安装界面（前台时等同点通知）。"""
        return self.client.execute_command(self.device, {
            "type": "shell.exec",
            "command": "am start -n com.synlove.androidterminal/.MainActivity --ez installUpdate true",
            "timeoutMs": 15000}, wait_seconds=60)


def main():
    """无参数；解析命令行并执行推送与安装。"""
    parser = argparse.ArgumentParser(description="把安卓安装包经中继直推到终端")
    parser.add_argument("--device", default="sonyXperia5III")
    parser.add_argument("--apk", default=os.path.join(os.path.dirname(os.path.dirname(ROOT)), "data", "apk",
                                                      "app-debug.apk"))
    parser.add_argument("--no-install", action="store_true")
    args = parser.parse_args()
    if not os.path.isfile(args.apk):
        raise SystemExit("安装包不存在：" + args.apk)
    pusher = AndroidUpdatePusher(args.device, args.apk, not args.no_install)
    size, digest, seconds = pusher.push()
    print(json.dumps({"pushed": size, "sha256": digest, "seconds": seconds}, ensure_ascii=False))
    if args.no_install:
        return 0
    print(json.dumps(pusher.install_cached(digest), ensure_ascii=False)[:400])
    print(json.dumps(pusher.open_installer(), ensure_ascii=False)[:300])
    return 0


if __name__ == "__main__":
    sys.exit(main())
