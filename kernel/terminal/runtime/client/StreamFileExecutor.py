"""功能：执行服务器签名的文件数据请求，连续读写原始二进制，沿用路径和暂存边界。

注册参数executor为已授权终端执行器；默认每次8MiB内存窗口，整文件无固定大小上限。
"""
import hashlib
import os
import stat


class StreamFileExecutor:
    """只扩展数据搬运，不开放shell或新的文件访问权限。"""

    def __init__(self, executor):
        """executor复用原文件与截图授权，未开放文件能力时不能注册本执行器。"""
        self.executor = executor
        self.files = executor.files
        self.limit = 8 * 1024 * 1024

    def execute_file(self, args, raw=b""):
        """args为验签后的动作参数，raw为独立附件；返回元数据和原始响应字节。"""
        action = args.get("action")
        if action == "capture":
            value = self.executor.capture_screen()
            if not value.get("ok"):
                return value, b""
            path = self.files.checked_path(value["path"])
            if value["bytes"] > self.limit:
                raise ValueError("截图超过单次数据限制")
            data = path.read_bytes()
            return value, data
        if action == "read":
            path = (self.files.load_session(args["uploadId"])[2] if args.get("uploadId")
                    else self.files.checked_path(args.get("path")))
            info = path.lstat()
            offset, size = args.get("offset", 0), args.get("size", self.limit)
            if (not stat.S_ISREG(info.st_mode) or
                    type(offset) is not int or offset < 0 or type(size) is not int or not 1 <= size <= self.limit):
                raise ValueError("文件读取范围无效")
            with path.open("rb") as reader:
                reader.seek(offset)
                data = reader.read(size)
            return {"ok": True, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                    "eof": offset + len(data) >= info.st_size}, data
        if action == "write":
            offset = args.get("offset")
            if (type(offset) is not int or offset < 0 or not 0 < len(raw) <= self.limit
                    or len(raw) != args.get("bytes")
                    or hashlib.sha256(raw).hexdigest() != args.get("sha256")):
                raise ValueError("文件附件大小或摘要错误")
            _, _, stage = self.files.load_session(args.get("uploadId"))
            with stage.open("r+b") as writer:
                writer.seek(0, os.SEEK_END)
                end = writer.tell()
                if offset < end:
                    writer.seek(offset)
                    if writer.read(len(raw)) != raw:
                        raise ValueError("重复写入内容不同")
                elif offset == end:
                    writer.write(raw)
                    writer.flush()
                    os.fsync(writer.fileno())
                else:
                    raise ValueError("文件写入存在空洞")
            return {"ok": True, "bytes": len(raw)}, b""
        if raw or action not in ("stat", "list", "begin", "commit", "abort"):
            raise ValueError("不支持的数据动作")
        return {"ok": True, **self.files.execute_request(args)}, b""
