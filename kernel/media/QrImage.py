"""功能：为通道扫码链接生成二维码 PNG。
实现：使用 qrcode 生成矩阵，使用标准库编码灰度 PNG，返回浏览器可显示的 data URL。
注册参数：content 为扫码链接或二维码内容；二维码边框默认 2 格、每格 8 像素。
"""
import base64
import struct
import zlib

class QrImage:
    """微信和 QQ 扫码共用的二维码图片编码器。"""

    @staticmethod
    def render(content, border=2, scale=8):
        """content 为非空二维码内容；border 为静区格数，scale 为每格像素；生成 PNG data URL。"""
        if not isinstance(content, str) or not content:
            raise ValueError("二维码内容不能为空")
        if not 1 <= border <= 8 or not 1 <= scale <= 16:
            raise ValueError("二维码尺寸参数无效")
        import qrcode
        code = qrcode.QRCode(border=border, box_size=scale)
        code.add_data(content)
        code.make(fit=True)
        matrix = code.get_matrix()
        size = len(matrix) * scale
        rows = bytearray()
        for line in matrix:
            pixels = bytes(0 if pixel else 255 for pixel in line for _ in range(scale))
            for _ in range(scale):
                rows.extend(b"\x00" + pixels)

        def chunk(tag, payload):
            """tag 为 PNG 块类型，payload 为块内容；编码长度和 CRC。"""
            return (struct.pack(">I", len(payload)) + tag + payload +
                    struct.pack(">I", zlib.crc32(tag + payload) & 0xffffffff))

        png = (b"\x89PNG\r\n\x1a\n" +
               chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 0, 0, 0, 0)) +
               chunk(b"IDAT", zlib.compress(bytes(rows))) + chunk(b"IEND", b""))
        return "data:image/png;base64," + base64.b64encode(png).decode("ascii")
