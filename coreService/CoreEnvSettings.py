"""核心启动环境设置。负责读取并保存启动器加载的 console.env。

注册参数：root 为项目根目录；默认不提供隐式根目录。只允许预登记的开关，
避免控制台通过任意键向后端进程注入环境变量。
"""

import os
import threading
from pathlib import Path


class CoreEnvSettings:
    """持有启动环境开关的唯一写入入口。"""

    KEYS = {
        "DSH_TIMELINE_ENABLED": "bool",
        "DSH_TIMELINE_PERSIST_REASONING": "bool",
        "DSH_TIMELINE_IDLE_HOURS": "number",
        "DSH_WIRE_ZH": "bool",
        "DSH_MEMORY_ENGINE": "engine",
        "DSH_MEMORY_CLOUD_MODEL": "text",
        "DSH_GEMMA_MIN_FREE_VRAM_MB": "number",
        "DSH_GRAPH_CHUNK_CHARS": "number",
        "DSH_WEIXIN_HEARTBEAT_IDLE_MS": "number",
        "DSH_WEIXIN_SEND_MIN_GAP_MS": "number",
        "DSH_OPENCODE_TIMEOUT_MS": "number",
        "DSH_CODEX_TIMEOUT_MS": "number",
    }

    def __init__(self, root):
        """root 为项目根；配置只写到该根目录的 config/console.env。"""
        self.path = Path(root) / "config" / "console.env"
        self.lock = threading.Lock()

    def read(self):
        """无参数；返回已登记开关的文件值与当前进程默认值。"""
        values = self.read_file()
        return {key: values.get(key, os.environ.get(key)) for key in self.KEYS}

    def read_file(self):
        """无参数；只解析启动配置文件，忽略未知键和注释。"""
        values = {}
        if self.path.is_file():
            for line in self.path.read_text(encoding="utf-8-sig").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                if key in self.KEYS:
                    values[key] = value.strip()
        return values

    def save(self, body):
        """body 为包含 key/value 的对象；校验后原子保存，并返回重启提示。"""
        if not isinstance(body, dict):
            raise ValueError("设置请求必须是对象")
        key, value = body.get("key"), body.get("value")
        kind = self.KEYS.get(key) if isinstance(key, str) else None
        if kind is None or not isinstance(value, str) or len(value) > 4096 or "\n" in value or "\r" in value:
            raise ValueError("未知或无效的启动开关")
        if kind == "bool" and value not in ("0", "1", "true", "false"):
            raise ValueError("布尔开关值无效")
        if kind == "engine" and value not in ("gemma", "cloud"):
            raise ValueError("记忆引擎值无效")
        if kind == "number" and (not value.isdecimal() or int(value) > 100000000):
            raise ValueError("数值开关值无效")
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            lines = self.path.read_text(encoding="utf-8-sig").splitlines() if self.path.is_file() else [
                "# 由 Core 服务保存；启动器读取后注入环境。", ""]
            kept = [line for line in lines if not ("=" in line and line.split("=", 1)[0].strip() == key)]
            kept.append(f"{key}={value}")
            content = "\n".join(kept) + "\n"
            temp = self.path.with_suffix(".env.tmp")
            temp.write_text(content, encoding="utf-8")
            temp.replace(self.path)
        return {"ok": True, "note": "已保存，重启后端服务后生效"}
