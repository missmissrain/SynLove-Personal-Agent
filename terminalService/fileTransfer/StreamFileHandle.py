"""功能：把流式VPS附件适配为文件句柄，每8MiB发送一次，结束时回读验证整文件。

注册参数endpoint为已验签端点、path为规范路径或暂存ID、mode为rb/wb。
"""
import hashlib


class StreamFileHandle:
    """256KiB上游读写不再对应心跳，每个8MiB窗口连续传输原始字节。"""

    def __init__(self, endpoint, path, mode):
        """endpoint/path/mode指定唯一会话；读写从零开始，内存最多8MiB。"""
        self.endpoint, self.path, self.mode = endpoint, path, mode
        self.offset, self.eof = 0, False
        self.buffer = bytearray()
        self.digest = hashlib.sha256()

    def __enter__(self):
        """无参数；返回本句柄。"""
        return self

    def __exit__(self, kind, error, trace):
        """kind/error/trace为上下文状态；异常时不再发送未提交的缓存。"""
        if kind is None:
            self.flush()
        self.buffer.clear()

    def flush(self):
        """无参数；把当前写缓存作为一次原始附件发出，等待该窗口的签名确认。"""
        if self.mode == "wb" and self.buffer:
            value = self.endpoint.request_file({"action": "write", "uploadId": self.path[6:],
                                               "offset": self.offset}, bytes(self.buffer))
            if value.get("bytes") != len(self.buffer):
                raise OSError("二进制写入不完整")
            self.offset += len(self.buffer)
            self.endpoint.sizes[self.path] = self.offset
            self.buffer.clear()

    def write(self, data):
        """data为上游字节块；最多缓存8MiB，不转换为Base64或逐块持久化命令。"""
        size = len(data)
        while data:
            count = min(len(data), 8 * 1024 * 1024 - len(self.buffer))
            self.buffer.extend(data[:count])
            data = data[count:]
            if len(self.buffer) == 8 * 1024 * 1024:
                self.flush()
        return size

    def read(self, size):
        """size为返回上限；一次预取最多8MiB，返回时计算完整文件摘要。"""
        if size < 0:
            raise ValueError("读取长度必须非负")
        if size == 0:
            return b""
        if not self.buffer and not self.eof:
            args = {"action": "read", "offset": self.offset, "size": 8 * 1024 * 1024}
            args.update({"uploadId": self.path[6:]} if self.path.startswith("stage:") else {"path": self.path})
            value = self.endpoint.request_file(args)
            data = value["rawData"]
            if len(data) != value.get("bytes") or (not data and not value["eof"]):
                raise OSError("二进制读取不完整")
            self.buffer.extend(data)
            self.eof = value["eof"]
        data = bytes(self.buffer[:size])
        del self.buffer[:size]
        self.offset += len(data)
        self.digest.update(data)
        if self.eof and not self.buffer:
            self.endpoint.hashes[self.path] = self.digest.hexdigest()
        return data
