"""功能：Core 所属的主子人格提示词存储。
实现：固定源文件、只替换主人格 personaPrefix 块、备份后原子写入。
注册参数：root 为项目根；角色仅允许 presenter 和 worker。
"""
import os
import re
import shutil
import time
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock
class PersonaStore:
    def __init__(self, root):
        """root 为 Core 项目根目录；构造时不读取提示词。"""
        self.root, self.lock = Path(root), RLock()
    def get_path(self, role):
        """role 为 presenter/worker；返回固定源文件，拒绝任意路径。"""
        if role not in ("presenter", "worker"): raise ValueError("未知提示词角色")
        return self.root / ("prompts/TaskExecution.md" if role == "worker" else "config/weixinDoubaoProfile.patch.yml")
    def read_block(self, text):
        """text 为 YAML 原文；只读取 personaPrefix 缩进块正文。"""
        lines = text.replace("\r\n", "\n").split("\n")
        for index, line in enumerate(lines):
            match = re.fullmatch(r"([ \t]*)personaPrefix:[ \t]*[|>]-?[ \t]*", line)
            if match:
                indent, body = len(match[1]), []
                for row in lines[index + 1:]:
                    if row.strip() and len(row) - len(row.lstrip()) <= indent: break
                    body.append(row[min(indent + 2, len(row)):])
                return "\n".join(body).rstrip()
        raise ValueError("配置中找不到 personaPrefix 块")
    def write_block(self, text, content):
        """text 为 YAML 原文；content 为新正文；保持其余配置及换行风格。"""
        newline = "\r\n" if "\r\n" in text else "\n"
        lines = text.replace("\r\n", "\n").split("\n")
        for index, line in enumerate(lines):
            match = re.fullmatch(r"([ \t]*)personaPrefix:[ \t]*[|>]-?[ \t]*", line)
            if match:
                indent, end = len(match[1]), index + 1
                while end < len(lines) and (not lines[end].strip() or len(lines[end]) - len(lines[end].lstrip()) > indent): end += 1
                body = [(" " * (indent + 2) + row) if row else "" for row in content.replace("\r\n", "\n").rstrip().split("\n")]
                return newline.join(lines[:index + 1] + body + lines[end:])
        raise ValueError("配置中找不到 personaPrefix 块，未做修改")
    def read_persona(self, role="presenter"):
        """role 为固定角色；读取实际运行源并返回正文与路径。"""
        path = self.get_path(role)
        raw = path.read_bytes().decode("utf-8-sig")
        return {"role": role, "path": str(path), "text": raw if role == "worker" else self.read_block(raw)}
    def save_persona(self, body):
        """body 含 role/text；校验后备份并原子替换目标提示词。"""
        if not isinstance(body, dict): raise ValueError("提示词参数无效")
        role, content = body.get("role", "presenter"), body.get("text")
        path = self.get_path(role)
        if not isinstance(content, str) or not content.strip() or len(content.encode("utf-8")) > 262144: raise ValueError("提示词不能为空且不能超过256KB")
        with self.lock:
            original = path.read_bytes().decode("utf-8-sig")
            text = content if role == "worker" else self.write_block(original, content)
            shutil.copy2(path, str(path) + ".bak-" + str(time.time_ns()))
            for old in sorted(path.parent.glob(path.name + ".bak-*"))[:-5]: old.unlink()
            temp = None
            try:
                with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False, newline="") as stream:
                    temp = Path(stream.name)
                    stream.write(text)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp, path)
            finally:
                if temp is not None: temp.unlink(missing_ok=True)
        note = "已保存；下次新建后台任务时生效，运行中的任务不受影响" if role == "worker" else "已保存主人格；重启 Agent 内核后生效"
        return {"ok": True, "role": role, "note": note}
