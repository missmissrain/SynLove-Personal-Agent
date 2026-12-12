"""签名中继文件端点：适配现有文件复制流程，继承设备公钥验证、命令去重与期限。

注册参数client/device为固定终端管理器与登记设备ID；timeout为总剩余秒数。
默认单请求最多35秒，整体期限不随每块重新计时。
"""
import errno
import time
import uuid
from types import SimpleNamespace
from terminalService.fileTransfer.FileEndpoint import FileEndpoint
from terminalService.fileTransfer.RelayFileHandle import RelayFileHandle


class RelayFileEndpoint:
    """提供与SSH端点相同的复制接口，文件操作使用专用类型报文。"""

    def __init__(self, client, device, timeout):
        """client为认证管理员API，device不得来自任意地址，timeout为单次传输总预算。"""
        self.client, self.device = client, device
        self.deadline = time.monotonic() + timeout
        self.sftp = True
        self.hashes = {}
        self.sizes = {}

    def request_file(self, args):
        """args为固定文件动作；拒绝pending当成功，不自动重新提交可能已写入的操作。"""
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("文件传输总期限已到")
        value = self.client.execute_command(self.device, {"type": "file", "params": args},
            wait_seconds=min(35, left))
        return self.check_reply(value)

    def request_files(self, args):
        """args最多8个按偏移排列的文件动作；有序提交后统一等待，兼容旧客户端。"""
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("文件传输总期限已到")
        batch = getattr(self.client, "execute_commands", None)
        if not callable(batch):
            return [self.request_file(item) for item in args]
        values = batch(self.device, [{"type": "file", "params": item} for item in args],
                       wait_seconds=min(35, left))
        if len(values) != len(args):
            raise OSError("文件流水线回执数量不一致")
        return [self.check_reply(value) for value in values]

    def check_reply(self, value):
        """value为文件操作结果；只接受真实成功，保留失败类型和待核对请求ID。"""
        if not value.get("ok"):
            if value.get("errno") == errno.ENOENT or value.get("error") == "FileNotFoundError":
                raise FileNotFoundError(errno.ENOENT, "远端路径不存在")
            if value.get("error") == "FileExistsError":
                raise FileExistsError("远端目标已存在")
            raise OSError("签名文件请求未完成：" + str(value.get("error", "pending")) +
                ("；待核对请求ID：" + str(value["requestId"]) if value.get("requestId") else ""))
        return value

    def normalize_path(self, path):
        """path为用户提供远端绝对路径；复用已有跨平台格式校验。"""
        return FileEndpoint(remote=True).normalize_path(path)

    def stat_path(self, path):
        """path为文件绝对路径；返回复制器所需的大小、类型与修改时间。"""
        value = self.request_file({"action": "stat", "path": path})
        self.sizes[path] = value["bytes"]
        return SimpleNamespace(st_mode=value["mode"], st_size=value["bytes"], st_mtime=value["mtime"])

    def list_path(self, path):
        """path为目录；只返回名称和元信息，不读取正文。"""
        value = self.request_file({"action": "list", "path": path})
        return {"entries": value["entries"], "truncated": value["truncated"]}

    def open_file(self, path, mode):
        """path为文件或暂存标识，mode为读取方式；仅返回流式读回句柄。"""
        if mode != "rb":
            raise ValueError("写入必须先创建暂存会话")
        return RelayFileHandle(self, path, mode)

    def create_stage(self, path):
        """path为最终目标；先创建同目录独占暂存，默认不允许覆盖最终文件。"""
        ident = uuid.uuid4().hex
        # 覆盖权限在发布前再次核验；创建暂存本身不会覆盖已有目标。
        value = self.request_file({"action": "begin", "path": path, "uploadId": ident, "overwrite": True})
        temp = "stage:" + value["uploadId"]
        self.sizes[temp] = 0
        return temp, RelayFileHandle(self, temp, "wb")

    def publish_file(self, temp, path, overwrite):
        """temp/path为当前上传和目标；用已读回的SHA-256核验后发布，不接受外部摘要。"""
        value = self.request_file({"action": "commit", "uploadId": temp[6:],
            "sha256": self.hashes[temp], "overwrite": overwrite})
        if value["sha256"] != self.hashes[temp]:
            raise OSError("远端发布校验失败")

    def remove_stage(self, temp):
        """temp为本次传输ID；只删除绑定的暂存文件和会话。"""
        self.request_file({"action": "abort", "uploadId": temp[6:]})
