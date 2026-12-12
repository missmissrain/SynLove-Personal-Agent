"""签名中继文件句柄：以最多8个16KiB块有序流水传输，流式校验，不把内容返回模型。

注册参数endpoint为已绑定设备端点、path为绝对路径或宿主暂存标识、mode仅rb/wb。
"""
import base64
import hashlib


class RelayFileHandle:
    """适配既有流式复制器，避免用远程命令拼装文件内容。"""

    def __init__(self, endpoint, path, mode):
        """endpoint/path/mode决定已授权文件，offset从0开始，不支持任意seek。"""
        self.endpoint, self.path, self.mode = endpoint, path, mode
        self.offset = 0
        self.digest = hashlib.sha256()
        self.eof = False
        self.buffer = bytearray()
        self.remote_eof = False

    def __enter__(self):
        """无参数；复用当前句柄，不再提交文件创建请求。"""
        return self

    def __exit__(self, kind, error, trace):
        """kind/error/trace为上下文结果；只关闭逻辑句柄，暂存由传输器统一收尾。"""
        self.close()

    def close(self):
        """无参数；网络请求没有持久文件句柄，无需远端关闭动作。"""
        pass

    def flush(self):
        """无参数；每次写请求已经fsync，返回时无需再排队刷新。"""
        pass

    def read(self, size):
        """size为本次最多返回字节数；有界预读8块，兼容变长读取，耗尽后保存完整摘要。"""
        if size < 0:
            raise ValueError("读取长度必须非负")
        if self.eof or size == 0:
            return b""
        if not self.buffer and not self.remote_eof:
            total = self.endpoint.sizes.get(self.path)
            count = 1 if total is None else min(8, max(1, (total - self.offset + 16383) // 16384))
            args = []
            for index in range(count):
                item = {"action": "read", "offset": self.offset + index * 16384,
                        "size": 16384}
                item.update({"uploadId": self.path[6:]} if self.path.startswith("stage:") else {"path": self.path})
                args.append(item)
            for item, value in zip(args, self.endpoint.request_files(args)):
                data = base64.b64decode(value["data"], validate=True)
                expected = None if total is None else min(16384, max(0, total - item["offset"]))
                if (len(data) != value.get("bytes") or
                        (expected is not None and len(data) != expected) or
                        (not data and not value["eof"]) or self.remote_eof):
                    raise OSError("文件块不完整或提前结束")
                self.buffer.extend(data)
                self.remote_eof = value["eof"]
        data = bytes(self.buffer[:size])
        del self.buffer[:size]
        self.offset += len(data); self.digest.update(data)
        if self.remote_eof and not self.buffer:
            self.eof = True
            self.endpoint.hashes[self.path] = self.digest.hexdigest()
        return data

    def write(self, data):
        """data为上游字节块；拆成16KiB有序写入，等待每块确认，禁止隐式重放。"""
        for start in range(0, len(data), 8 * 16384):
            parts = [data[offset:offset + 16384] for offset in range(start, min(len(data), start + 8 * 16384), 16384)]
            args = [{"action": "write", "uploadId": self.path[6:], "offset": self.offset + index * 16384,
                     "data": base64.b64encode(part).decode("ascii")} for index, part in enumerate(parts)]
            replies = self.endpoint.request_files(args)
            if any(value.get("bytes") != len(part) for value, part in zip(replies, parts)):
                raise OSError("文件块写入不完整")
            self.offset += sum(map(len, parts))
            self.endpoint.sizes[self.path] = self.offset
        return len(data)
