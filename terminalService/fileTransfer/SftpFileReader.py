"""功能：为受信SFTP读取提供有界并行预读，避免每32KiB等待一次网络往返。

注册参数handle为已打开SFTP文件；默认8个并发、单次最多256KiB，不预取整个文件。
"""


class SftpFileReader:
    """只管理顺序读取，文件内容仍由复制器检查总大小、源变化和SHA-256。"""

    def __init__(self, handle):
        """handle为独占读取句柄；初始化远端大小和当前偏移，不创建后台无限预读。"""
        self.handle = handle
        self.size = handle.stat().st_size
        self.offset = 0

    def __enter__(self):
        """无参数；进入上下文，返回当前有界读取器。"""
        return self

    def __exit__(self, kind, error, trace):
        """kind/error/trace为上下文结果；关闭底层读取句柄。"""
        self.handle.close()

    def read(self, size):
        """size为期望读取上限；一次并行读取最多8个32KiB块并按偏移顺序返回。"""
        count = min(size, 256 * 1024, max(0, self.size - self.offset))
        if count <= 0:
            return b""
        chunks = [(offset, min(32768, self.offset + count - offset))
                  for offset in range(self.offset, self.offset + count, 32768)]
        data = b"".join(self.handle.readv(chunks, max_concurrent_prefetch_requests=8))
        if len(data) != count:
            raise OSError("SFTP预读块不完整")
        self.offset += len(data)
        return data
