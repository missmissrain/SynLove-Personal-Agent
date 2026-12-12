"""功能：安卓安装包的唯一分发入口——算摘要、经中继推送到缓存、触发缓存安装。

实现：文件传输复用 TerminalArtifacts，安装通过统一终端指令出口；
     不读命令行、不打印进度，CLI 只做参数解析后调用本类。
注册参数：device 为目标设备；apk 为安装包路径；root 为主仓库根（默认取所在服务目录的上一级）。
默认缓存路径 cache/update.apk；默认安装前校验 SHA-256。
"""

import hashlib
import time
from pathlib import Path


class OtaUpdater:
    """安装包推送与安装的唯一实现；工具脚本与自迭代都调用它。"""

    def __init__(self, device, apk, root=None, target="cache/update.apk"):
        """device 为设备 ID；apk 为包路径；root 为主仓库根；target 为终端缓存路径。"""
        self.root = Path(root or Path(__file__).resolve().parents[1]).resolve()
        self.device = str(device)
        self.apk = Path(apk).resolve()
        self.target = str(target)
        self._artifacts = None
        self._gateway = None

    def digest(self):
        """无参数；返回安装包 SHA-256 十六进制摘要。"""
        sha = hashlib.sha256()
        with self.apk.open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                sha.update(block)
        return sha.hexdigest()

    def artifacts(self):
        """无参数；懒加载共享终端文件传输。"""
        if self._artifacts is None:
            from terminalService.TerminalArtifacts import TerminalArtifacts
            self._artifacts = TerminalArtifacts(self.root, self.gateway())
        return self._artifacts

    def gateway(self):
        """无参数；懒加载统一终端出口。"""
        if self._gateway is None:
            from kernel.terminal.TerminalGateway import TerminalGateway
            self._gateway = TerminalGateway(self.root)
        return self._gateway

    def push(self):
        """无参数；把安装包推到终端缓存，返回 (字节数, 摘要, 秒数)。"""
        if not self.apk.is_file():
            raise FileNotFoundError("安装包不存在：" + str(self.apk))
        size = self.apk.stat().st_size
        digest = self.digest()
        started = time.time()
        self.artifacts().upload_file(self.device, str(self.apk), self.target)
        return size, digest, round(time.time() - started, 1)

    def install_cached(self, digest):
        """digest 为期望摘要；调用终端缓存安装并返回回执。"""
        return self.gateway().dispatch(self.device, "update", {
            "action": "install", "useCache": True, "sha256": digest},
            wait_seconds=180)

    def push_and_install(self):
        """无参数；推送后立即触发安装，返回推送摘要与安装回执。"""
        size, digest, seconds = self.push()
        receipt = self.install_cached(digest)
        return {"pushed": size, "sha256": digest, "seconds": seconds, "install": receipt}
