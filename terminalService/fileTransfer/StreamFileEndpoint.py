"""功能：优先用VPS二进制长连接搬运文件，复用已有路径、元数据、发布和校验契约。

注册参数client为服务器流式客户端、device为授权设备、timeout为本次剩余期限。
"""
import time
from terminalService.fileTransfer.RelayFileEndpoint import RelayFileEndpoint
from terminalService.fileTransfer.StreamFileHandle import StreamFileHandle


class StreamFileEndpoint(RelayFileEndpoint):
    """替换文件数据传输，不改变调用方API、默认不覆盖或最终哈希验证。"""
    transport = "vps-binary-stream"

    def request_file(self, args, data=b""):
        """args/data为固定文件动作和独立附件；不自动降级重放已提交的写入。"""
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("文件数据通道总期限已到")
        return self.check_reply(self.client.execute_file(self.device, args, data, timeout=left))

    def open_file(self, path, mode):
        """path/mode为读取目标；写入只允许由create_stage建立。"""
        if mode != "rb":
            raise ValueError("写入必须先创建暂存会话")
        return StreamFileHandle(self, path, mode)

    def create_stage(self, path):
        """path为最终目标；沿用随机暂存会话，改由二进制句柄发送数据。"""
        temp, _ = super().create_stage(path)
        return temp, StreamFileHandle(self, temp, "wb")
