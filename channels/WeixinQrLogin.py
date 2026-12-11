"""功能：通道服务统一执行微信 iLink 扫码请求和状态轮询。
实现：保留客户端身份与已有令牌，隔离扫码票据的接入点，确认后保存凭据。
注册参数：root 为工程根；凭据目录由 SYNLOVE_MODEL_CONFIG_DIR 指定，默认官方 iLink 地址。
"""
import base64
import os
import struct
import threading
import time
import zlib

from services.WeixinCredentials import WeixinCredentials
from kernel.transport.HttpJson import JsonHttpClient, decode_json, encode_json, path_segment


class WeixinQrLogin:
    """控制台和 CLI 共用的微信扫码协议。"""

    def __init__(self, root):
        """root 为工程根；准备凭据入口与票据接入点缓存。"""
        self.credentials = WeixinCredentials(root)
        self.sessions = {}
        self.lock = threading.Lock()

    def _request(self, method, url, body=None, timeout=35):
        """method/url/body 为 iLink 请求；timeout 为秒数；使用统一 HTTP 客户端和身份头。"""
        client = JsonHttpClient(token=None, timeout=timeout, limit=2 * 1024 * 1024,
                                proxy=True, redirect=False,
                                headers={"iLink-App-Id": os.environ.get("WEIXIN_ILINK_APP_ID", "bot"),
                                         "iLink-App-ClientVersion": os.environ.get("WEIXIN_ILINK_APP_VERSION", "132105")})
        status, raw = client.request_response(method, url, encode_json(body), timeout=timeout,
                                              limit=2 * 1024 * 1024, accept_errors=True)
        if status >= 400:
            raise RuntimeError("iLink HTTP %s" % status)
        return decode_json(raw)

    def _image(self, content):
        """content 为二维码内容；返回 PNG data URL，供控制台显示。"""
        import qrcode
        code = qrcode.QRCode(border=2, box_size=8)
        code.add_data(content)
        code.make(fit=True)
        matrix = code.get_matrix()
        scale = 8
        size = len(matrix) * scale
        rows = bytearray()
        for line in matrix:
            pixels = bytes(0 if pixel else 255 for pixel in line for _ in range(scale))
            for _ in range(scale):
                rows.extend(b"\x00" + pixels)

        def chunk(tag, payload):
            """tag 为 PNG 块类型，payload 为块内容；编码长度与 CRC。"""
            return (struct.pack(">I", len(payload)) + tag + payload +
                    struct.pack(">I", zlib.crc32(tag + payload) & 0xffffffff))

        png = (b"\x89PNG\r\n\x1a\n" +
               chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 0, 0, 0, 0)) +
               chunk(b"IDAT", zlib.compress(bytes(rows))) + chunk(b"IEND", b""))
        return "data:image/png;base64," + base64.b64encode(png).decode("ascii")

    def begin(self, with_image=True):
        """with_image 决定是否渲染 PNG；向 iLink 请求二维码并保存票据接入点。"""
        base = self.credentials.base_url()
        data = self._request("POST", base + "/ilink/bot/get_bot_qrcode?bot_type=3",
                             {"local_token_list": self.credentials.local_tokens()})
        ticket = data.get("qrcode")
        content = data.get("qrcode_img_content")
        if not ticket or not content:
            raise RuntimeError("iLink 未返回二维码")
        with self.lock:
            now = time.time()
            self.sessions = {key: value for key, value in self.sessions.items() if value[1] > now}
            self.sessions[str(ticket)] = (base, now + 600)
        result = {"qrcode": str(ticket), "content": str(content), "base": base}
        if with_image:
            result["image"] = self._image(str(content))
        return result

    def poll(self, ticket, verify_code=None, save=True):
        """ticket 为扫码票据，verify_code 为手机配对码；save 控制确认时是否写凭据。"""
        with self.lock:
            session = self.sessions.get(str(ticket))
        if session is None or session[1] <= time.time():
            raise ValueError("微信二维码票据不存在或已过期")
        base = session[0]
        query = "qrcode=" + path_segment(str(ticket))
        if verify_code:
            query += "&verify_code=" + path_segment(str(verify_code))
        try:
            data = self._request("GET", base + "/ilink/bot/get_qrcode_status?" + query)
        except (OSError, TimeoutError):
            return {"status": "wait"}
        status = data.get("status") or "wait"
        if status == "scaned_but_redirect" and data.get("redirect_host"):
            host = str(data["redirect_host"])
            if "/" in host or "@" in host or ":" in host:
                raise ValueError("iLink 重定向地址无效")
            base = "https://" + host
            with self.lock:
                self.sessions[str(ticket)] = (base, session[1])
            return {"status": status, "base": base}
        if status == "confirmed":
            token, bot_id = data.get("bot_token"), data.get("ilink_bot_id")
            if not token or not bot_id:
                raise RuntimeError("iLink 未返回完整凭据")
            if save:
                self.credentials.save(str(token), str(bot_id), str(data.get("ilink_user_id") or ""),
                                      data.get("baseurl"))
            with self.lock:
                self.sessions.pop(str(ticket), None)
            return {"status": status, "bot_id": str(bot_id),
                    "note": "新凭据已写入，重启后端服务后生效" if save else "未写入凭据"}
        return {"status": status}
