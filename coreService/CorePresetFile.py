"""Core 人格 preset 文件入口。

功能：集中读取和保存当前 Harness preset，供控制台通过 HTTP 修改工具挂载。
实现：固定文件名、限制 preset 名，按内容摘要校验并原子替换，保留最近五份备份。
注册参数：root 为项目根；DSH_HOME 可指定 Harness 运行目录，DSH_AGENT_PRESET 默认 weixin-lite。
"""

import hashlib
import os
import re
from pathlib import Path
from threading import Lock


class CorePresetFile:
    """Core 持有 preset 文件及并发写入保护。"""

    def __init__(self, root):
        """root 为项目根；定位当前 Harness preset，不在构造时创建文件。"""
        home = Path(os.environ.get("DSH_HOME") or (Path(root) / "runtime" / "dsh"))
        name = os.environ.get("DSH_AGENT_PRESET", "weixin-lite")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", name):
            raise ValueError("preset 名称无效")
        self.path = home / ".agent-presets" / name / "agent.cordis.yml"
        self.name = name
        self.lock = Lock()

    def read(self):
        """无参数；读取当前文本与 SHA-256，供控制台进行有条件修改。"""
        if not self.path.is_file():
            return {"ok": True, "exists": False, "path": str(self.path), "preset": self.name,
                    "text": "", "sha256": ""}
        text = self.path.read_text(encoding="utf-8")
        return {"ok": True, "exists": True, "path": str(self.path), "preset": self.name,
                "text": text, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}

    def save(self, body):
        """body 含新文本及 expectedSha256；仅在现有版本匹配时备份并原子写入。"""
        text = body.get("text") if isinstance(body, dict) else None
        expected = body.get("expectedSha256") if isinstance(body, dict) else None
        if not isinstance(text, str) or not text or len(text.encode("utf-8")) > 900 * 1024:
            raise ValueError("preset 文本无效")
        if not isinstance(expected, str) or not re.fullmatch(r"[a-f0-9]{64}", expected):
            raise ValueError("preset 版本无效")
        with self.lock:
            if not self.path.is_file():
                raise ValueError("preset 文件不存在")
            old = self.path.read_bytes()
            if hashlib.sha256(old).hexdigest() != expected:
                raise ValueError("preset 已被其他进程修改")
            backup = self.path.with_name(self.path.name + ".bak-" + expected[:16])
            if not backup.exists():
                backup.write_bytes(old)
            temporary = self.path.with_name(self.path.name + ".tmp")
            try:
                temporary.write_text(text, encoding="utf-8")
                os.replace(temporary, self.path)
            finally:
                temporary.unlink(missing_ok=True)
            backups = sorted(self.path.parent.glob(self.path.name + ".bak-*"),
                             key=lambda path: path.stat().st_mtime)
            for item in backups[:-5]:
                item.unlink()
        return self.read()
