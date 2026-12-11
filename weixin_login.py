"""功能：微信 iLink 命令行扫码入口。
实现：复用 Channels 扫码协议和凭据仓储；终端只负责展示和配对码输入。
注册参数：--no-write 不保存凭据；--timeout 默认 480 秒；工程根为本文件所在目录。
"""
import argparse
import sys
import time
from pathlib import Path

from channels.WeixinQrLogin import WeixinQrLogin


def render_qrcode(content):
    """content 为二维码内容；尽量在终端绘制，失败时仍打印原始链接。"""
    try:
        import qrcode
        code = qrcode.QRCode(border=1)
        code.add_data(content)
        code.make(fit=True)
        code.print_ascii(invert=True)
    except (ImportError, OSError):
        print("无法在终端绘制二维码，请使用下方链接")


def main():
    """无参数；按命令行参数申请二维码、轮询扫码并保存结果。"""
    parser = argparse.ArgumentParser(description="微信 iLink 独立登录器")
    parser.add_argument("--no-write", action="store_true", help="确认后不保存凭据")
    parser.add_argument("--timeout", type=int, default=480, help="等待扫码的秒数")
    args = parser.parse_args()
    login = WeixinQrLogin(Path(__file__).resolve().parent)
    try:
        current = login.begin(with_image=False)
    except (ValueError, RuntimeError, OSError) as error:
        print("[失败] 获取二维码：%s" % error)
        return 1
    print("已有本地 token：%d 个" % len(login.credentials.local_tokens()))
    print("请用手机微信扫描二维码：")
    render_qrcode(current["content"])
    print("二维码链接：%s" % current["content"])
    deadline = time.monotonic() + max(1, args.timeout)
    refresh = 1
    verify_code = None
    while time.monotonic() < deadline:
        try:
            result = login.poll(current["qrcode"], verify_code=verify_code,
                                save=not args.no_write)
        except (ValueError, RuntimeError, OSError) as error:
            print("[失败] 扫码状态：%s" % error)
            return 1
        status = result["status"]
        if status == "wait":
            sys.stdout.write(".")
            sys.stdout.flush()
        elif status == "scaned":
            verify_code = None
            print("\n已扫描，等待确认")
        elif status == "need_verifycode":
            verify_code = input("请输入手机微信显示的配对码：").strip()
        elif status == "scaned_but_redirect":
            print("\n接入点已切换：%s" % result["base"])
        elif status == "expired":
            refresh += 1
            if refresh > 3:
                print("\n二维码多次失效，请重试")
                return 1
            current = login.begin(with_image=False)
            render_qrcode(current["content"])
            print("二维码链接：%s" % current["content"])
        elif status == "verify_code_blocked":
            print("\n配对码多次错误，请稍后再试")
            return 1
        elif status == "binded_redirect":
            print("\n微信已绑定，原凭据仍可使用")
            return 0
        elif status == "confirmed":
            print("\n登录完成：%s" % result["bot_id"])
            print(result["note"])
            return 0
        time.sleep(1)
    print("\n等待超时，请重试")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
