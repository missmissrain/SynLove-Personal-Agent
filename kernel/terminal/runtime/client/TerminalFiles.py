"""终端文件执行器：通过既有签名链路读写分块文件，无需新增SSH端口或管理员服务。

注册参数root为本机运行目录，暂存会话仅保存在root/fileTransfers；
兼容通道单块16KiB、整文件无固定大小上限，拒绝链接、相对路径和默认覆盖。
"""
import base64
import hashlib
import json
import os
import re
import stat
import uuid
from pathlib import Path


class TerminalFiles:
    """执行服务器已签名且本机明确开放的文件操作，内容不经过模型上下文。"""

    def __init__(self, root):
        """root为本机私有运行目录；只在首次创建传输时建立元数据目录。"""
        self.root = Path(root) / "fileTransfers"
        self.chunk = 65536

    def checked_path(self, value):
        """value为用户选定绝对路径；拒绝路径穿越及任意祖先目录的重解析链接。"""
        if not isinstance(value, str) or "\0" in value or len(value) > 4000:
            raise ValueError("文件路径无效")
        path = Path(value)
        if not path.is_absolute() or ".." in path.parts:
            raise ValueError("文件路径必须为绝对路径")
        if os.name == "nt" and (str(path).startswith(("\\\\", "\\\\?\\")) or
                any(":" in part or part.endswith((".", " ")) or
                    part.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *("COM" + str(i) for i in range(1, 10)), *("LPT" + str(i) for i in range(1, 10))}
                    for part in path.parts[1:])):
            raise ValueError("拒绝设备路径、备用数据流或特殊文件名")
        for item in [path, *path.parents]:
            try:
                info = item.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise ValueError("文件路径包含链接或重解析目录")
        return path

    def session_path(self, ident):
        """ident为宿主生成的32位传输ID；只定位固定元数据文件。"""
        if not isinstance(ident, str) or not re.fullmatch("[a-f0-9]{32}", ident):
            raise ValueError("传输标识无效")
        return self.root / (ident + ".json")

    def load_session(self, ident):
        """ident为已有传输ID；重新核验记录内暂存路径与最终路径的绑定。"""
        meta = json.loads(self.session_path(ident).read_text(encoding="utf-8"))
        target = self.checked_path(meta["target"])
        stage = self.checked_path(meta["stage"])
        if stage != Path(str(target) + ".synlove-" + ident + ".part"):
            raise ValueError("暂存路径不匹配")
        return meta, target, stage

    def run_request(self, args):
        """args为文件动作参数；返回受控错误代码，未知动作不得退回执行命令。"""
        try:
            return {"ok": True, **self.execute_request(args)}
        except (OSError, ValueError, KeyError) as exc:
            return {"ok": False, "error": type(exc).__name__, "errno": getattr(exc, "errno", None)}

    def execute_request(self, args):
        """args.action选择stat/list/read/begin/write/commit/abort，所有请求均受大小限制。"""
        action = args.get("action")
        if action in ("stat", "list", "read"):
            if args.get("uploadId"):
                _, _, path = self.load_session(args["uploadId"])
            else:
                path = self.checked_path(args.get("path"))
            info = path.lstat()
            if action == "stat":
                return {"mode": info.st_mode, "bytes": info.st_size, "mtime": info.st_mtime}
            if action == "list":
                if not stat.S_ISDIR(info.st_mode):
                    raise ValueError("不是目录")
                entries = []
                with os.scandir(path) as iterator:
                    for item in iterator:
                        data = item.stat(follow_symlinks=False)
                        kind = "link" if item.is_symlink() else "directory" if stat.S_ISDIR(data.st_mode) else "file"
                        entries.append({"name": item.name, "type": kind, "bytes": data.st_size})
                        if len(entries) > 200:
                            break
                return {"entries": entries[:200], "truncated": len(entries) > 200}
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("只读取普通文件")
            offset, size = args.get("offset", 0), args.get("size", self.chunk)
            if type(offset) is not int or offset < 0 or type(size) is not int or not 1 <= size <= self.chunk:
                raise ValueError("分块范围无效")
            with path.open("rb") as reader:
                reader.seek(offset)
                data = reader.read(size)
            return {"data": base64.b64encode(data).decode("ascii"), "bytes": len(data), "eof": offset + len(data) >= info.st_size}
        if action == "begin":
            target = self.checked_path(args.get("path"))
            ident = args.get("uploadId", uuid.uuid4().hex)
            meta_path = self.session_path(ident)
            stage = Path(str(target) + ".synlove-" + ident + ".part")
            overwrite = args.get("overwrite", False)
            if type(overwrite) is not bool:
                raise ValueError("覆盖参数无效")
            if target.exists() and (not overwrite or not target.is_file()):
                raise FileExistsError("目标已存在")
            self.root.mkdir(parents=True, exist_ok=True)
            # 目标父目录可能尚未创建（如 SynLoveMedia），上传前自动建好。
            target.parent.mkdir(parents=True, exist_ok=True)
            with meta_path.open("x", encoding="utf-8") as writer:
                json.dump({"target": str(target), "stage": str(stage), "overwrite": overwrite}, writer)
            try:
                with stage.open("xb"):
                    pass
            except Exception:
                meta_path.unlink()
                raise
            return {"uploadId": ident}
        meta, target, stage = self.load_session(args.get("uploadId"))
        if action == "write":
            encoded, offset = args.get("data"), args.get("offset")
            if not isinstance(encoded, str) or len(encoded) > 90000 or type(offset) is not int or offset < 0:
                raise ValueError("文件块无效")
            data = base64.b64decode(encoded, validate=True)
            if not data or len(data) > self.chunk:
                raise ValueError("文件块超过限制")
            with stage.open("r+b") as writer:
                writer.seek(0, os.SEEK_END)
                size = writer.tell()
                if offset < size:
                    writer.seek(offset)
                    if writer.read(len(data)) != data:
                        raise ValueError("重复块内容不同")
                elif offset == size:
                    writer.write(data); writer.flush(); os.fsync(writer.fileno())
                else:
                    raise ValueError("文件块不连续")
            return {"bytes": len(data)}
        if action == "commit":
            expected = args.get("sha256", "")
            if not re.fullmatch("[a-f0-9]{64}", expected):
                raise ValueError("缺少完整校验值")
            digest = hashlib.sha256()
            with stage.open("rb") as reader:
                for part in iter(lambda: reader.read(262144), b""):
                    digest.update(part)
            if digest.hexdigest() != expected:
                raise ValueError("暂存文件校验不一致")
            self.checked_path(str(target))
            overwrite = args.get("overwrite", False)
            if type(overwrite) is not bool:
                raise ValueError("覆盖参数无效")
            if overwrite and meta["overwrite"]:
                if target.exists() and not target.is_file():
                    raise ValueError("拒绝覆盖特殊文件")
                os.replace(stage, target)
            else:
                os.link(stage, target)
                stage.unlink()
            self.session_path(args["uploadId"]).unlink()
            return {"sha256": expected, "bytes": target.stat().st_size}
        if action == "abort":
            if stage.exists():
                stage.unlink()
            self.session_path(args["uploadId"]).unlink()
            return {}
        raise ValueError("未知文件动作")
