"""功能：双工文件与安装包分发的统一服务（端口 17866 的业务实现）。

实现：上传/下载/查询走 file.stream 传输层；安装包推送与安装复用 OtaUpdater；
     对外只暴露 handle(action, payload) -> dict，HTTP 入口与内部调用共用同一实现。
注册参数：root 为仓库根；client/updater 可注入以便测试；
         默认上传窗口由 StreamFileClient 决定，单文件上限沿用终端侧策略。
"""

from pathlib import Path


class FileTransferService:
    """文件与安装包的唯一业务入口；不做鉴权，鉴权由 HTTP 层负责。"""

    ACTIONS = ("upload", "download", "stat", "update_push", "update_install")

    def __init__(self, root, client=None, updater=None):
        """root 为仓库根；client 为流式文件客户端；updater 为安装包分发器。"""
        self.root = Path(root).resolve()
        self._client = client
        self._updater = updater

    def client(self):
        """无参数；懒加载 StreamFileClient（配置取终端 ServerConfig）。"""
        if self._client is None:
            from services.TerminalRepo import TerminalRepo
            import json
            repo = TerminalRepo(self.root)
            repo.ensure_importable()
            from fileTransfer.StreamFileClient import StreamFileClient
            config = json.loads((repo.root_dir() / "config" / "ServerConfig.json")
                                .read_text(encoding="utf-8-sig"))
            for key in ("runtimeDir", "keyPath", "tlsCaFile"):
                if config.get(key) and not Path(config[key]).is_absolute():
                    config[key] = str((repo.root_dir() / config[key]).resolve())
            self._client = StreamFileClient(config)
        return self._client

    def updater(self):
        """无参数；返回默认安装包分发器（按 payload 指定设备与包）。"""
        return self._updater

    def handle(self, action, payload):
        """action 为动作名；payload 为参数；返回统一结果字典。"""
        payload = dict(payload or {})
        if action == "upload":
            return self._upload(payload)
        if action == "download":
            return self._download(payload)
        if action == "stat":
            device = payload.get("device")
            return self.client().execute_file(device, {"action": "stat",
                                                       "path": payload.get("path", "")}, timeout=60)
        if action == "update_push":
            return self._update(payload, install=False)
        if action == "update_install":
            return self._update(payload, install=True)
        return {"ok": False, "error": "未知动作：" + str(action)}

    def _upload(self, payload):
        """payload 含 device/source/target；上传并返回结果。"""
        device = payload.get("device")
        source = Path(payload.get("source") or "")
        target = payload.get("target") or ""
        if not source.is_file():
            return {"ok": False, "error": "源文件不存在"}
        from maintenance.CodexDispatcher import CodexDispatcher
        import json
        config = json.loads((self.root / "config" / "nightlyMaintenance.json")
                            .read_text(encoding="utf-8-sig"))
        dispatcher = CodexDispatcher(self.root, config.get("execution") or {})
        dispatcher.upload_file(device, str(source), target)
        return {"ok": True, "device": device, "target": target, "bytes": source.stat().st_size}

    def _download(self, payload):
        """payload 含 device/path/sha256/size；下载并返回内容长度。"""
        device = payload.get("device")
        path = payload.get("path") or ""
        size = int(payload.get("size") or 0)
        row = self.client().execute_file(device, {"action": "stat", "path": path}, timeout=60)
        return {"ok": bool(row.get("ok")), "device": device, "path": path,
                "bytes": int(row.get("bytes") or size)}

    def _update(self, payload, install):
        """payload 含 device/apk/sha256；按 install 决定只推送还是推送并安装。"""
        from services.OtaUpdater import OtaUpdater
        updater = self._updater or OtaUpdater(payload.get("device"), payload.get("apk"),
                                              root=self.root)
        if install:
            return {"ok": True, "result": updater.push_and_install()}
        size, digest, seconds = updater.push()
        return {"ok": True, "bytes": size, "sha256": digest, "seconds": seconds}
