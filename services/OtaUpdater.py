"""功能：安卓安装包的唯一分发入口——算摘要、经中继推送到缓存、触发缓存安装。

实现：调度复用 CodexDispatcher 的流式上传，安装复用终端 update 指令；
     不读命令行、不打印进度，CLI 只做参数解析后调用本类。
注册参数：device 为目标设备；apk 为安装包路径；root 为主仓库根（默认取本文件上一级）。
默认缓存路径 cache/update.apk；默认安装前校验 SHA-256。
"""

import hashlib
import json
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
        self._dispatcher = None
        self._client = None

    def digest(self):
        """无参数；返回安装包 SHA-256 十六进制摘要。"""
        sha = hashlib.sha256()
        with self.apk.open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                sha.update(block)
        return sha.hexdigest()

    def dispatcher(self):
        """无参数；懒加载流式上传调度器。"""
        if self._dispatcher is None:
            from maintenance.CodexDispatcher import CodexDispatcher
            config = json.loads((self.root / "config" / "nightlyMaintenance.json")
                                .read_text(encoding="utf-8-sig"))
            self._dispatcher = CodexDispatcher(self.root, config.get("execution") or {})
        return self._dispatcher

    def client(self):
        """无参数；懒加载终端 API 客户端。"""
        if self._client is None:
            from services.TerminalRepo import TerminalRepo
            TerminalRepo(self.root).ensure_importable()
            from terminalConnection.client.TerminalApiClient import TerminalApiClient
            self._client = TerminalApiClient(str(self.root / "config" / "terminalConnection.json"))
        return self._client

    def push(self):
        """无参数；把安装包推到终端缓存，返回 (字节数, 摘要, 秒数)。"""
        if not self.apk.is_file():
            raise FileNotFoundError("安装包不存在：" + str(self.apk))
        size = self.apk.stat().st_size
        digest = self.digest()
        started = time.time()
        self.dispatcher().upload_file(self.device, str(self.apk), self.target)
        return size, digest, round(time.time() - started, 1)

    def install_cached(self, digest):
        """digest 为期望摘要；调用终端缓存安装并返回回执。"""
        return self.client().execute_command(self.device, {
            "type": "update", "action": "install", "useCache": True, "sha256": digest},
            wait_seconds=180)

    def push_and_install(self):
        """无参数；推送后立即触发安装，返回推送摘要与安装回执。"""
        size, digest, seconds = self.push()
        receipt = self.install_cached(digest)
        return {"pushed": size, "sha256": digest, "seconds": seconds, "install": receipt}
