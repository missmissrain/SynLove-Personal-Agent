"""后台连接偏好设置。

功能：由 Core 保存控制台选择的本地或远端后台地址及探测结果。
实现：限制字段与服务名，使用共享 AtomicJson 原子写入；不保存访问密钥。
注册参数：root 为项目根目录；默认模式 local、主机 127.0.0.1、探测半径 12。
"""

import json
import re
from pathlib import Path
from threading import Lock

from kernel.storage.AtomicJson import AtomicJson


class CoreBackendPreference:
    """Core 对 backendService.json 的唯一读写入口。"""

    DEFAULT = {"version": 1, "mode": "local", "host": "127.0.0.1",
               "protocol": "http", "scanRadius": 12, "resolved": {}}

    def __init__(self, root):
        """root 为项目根；构造时不修改偏好文件。"""
        self.path = Path(root) / "config" / "backendService.json"
        self.lock = Lock()

    def read(self):
        """无参数；返回持久化的后台连接偏好，缺失时返回默认值。"""
        if not self.path.is_file():
            return dict(self.DEFAULT)
        data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("后台连接配置无效")
        return {**self.DEFAULT, **{key: data[key] for key in
                                 ("mode", "host", "protocol", "scanRadius", "resolved") if key in data}}

    def save(self, body):
        """body 为控制台提交的连接偏好；校验后原子保存，不接收凭据。"""
        if not isinstance(body, dict) or "apiKey" in body or "secrets" in body:
            raise ValueError("后台连接偏好不接受密钥")
        mode = body.get("mode")
        protocol = body.get("protocol", "http")
        host = body.get("host")
        radius = body.get("scanRadius")
        resolved = body.get("resolved", {})
        if mode not in ("local", "remote") or protocol not in ("http", "https"):
            raise ValueError("后台连接模式或协议无效")
        if not isinstance(host, str) or not re.fullmatch(r"[a-zA-Z0-9.:[\]-]{1,255}", host):
            raise ValueError("后台服务器地址格式不正确")
        if isinstance(radius, bool) or not isinstance(radius, int) or not 1 <= radius <= 64:
            raise ValueError("探测半径超出范围")
        if not isinstance(resolved, dict) or any(name not in ("tts", "asr", "llm")
                                                  for name in resolved):
            raise ValueError("探测服务名无效")
        clean = {}
        for name, row in resolved.items():
            if (not isinstance(row, dict) or isinstance(row.get("port"), bool) or
                    not isinstance(row.get("port"), int) or not 1 <= row["port"] <= 65535):
                raise ValueError("探测端口无效")
            endpoint = row.get("endpoint")
            checked = row.get("checkedAt")
            if not isinstance(endpoint, str) or len(endpoint) > 512 or not isinstance(checked, str) or len(checked) > 64:
                raise ValueError("探测结果无效")
            clean[name] = {"port": row["port"], "endpoint": endpoint, "checkedAt": checked}
        value = {**self.DEFAULT, "mode": mode, "host": host, "protocol": protocol,
                 "scanRadius": radius, "resolved": clean}
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            AtomicJson.write(self.path, value)
        return {"ok": True, "config": value}
