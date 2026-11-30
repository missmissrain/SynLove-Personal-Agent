"""功能：视频插件统一入口，负责参数校验并调用视频分析流水线。
实现：分析进程统一经 ProcessManager 执行，输出只接受服务报告目录内的可验证报表。
注册参数：root 为项目根；executor 可注入假执行器，默认使用共享进程管理器。
"""
import sys
from pathlib import Path

from kernel.process.ProcessManager import ProcessManager


class Plugin:
    """视频分析能力的插件入口。"""

    def __init__(self, root=None, executor=None):
        """root 为项目根；executor 为测试用进程执行器。"""
        self.root = Path(root) if root else Path(__file__).resolve().parents[3]
        self.executor = executor

    def capabilities(self):
        """无参数；返回视频插件能力名。"""
        return ["video"]

    def handle(self, action, payload):
        """action 必须为 digest；payload 含 pathOrUrl、frames、language。"""
        if action != "digest":
            raise ValueError("未知视频动作：" + str(action))
        target = str((payload or {}).get("pathOrUrl") or "").strip()
        if not target:
            raise ValueError("pathOrUrl 不能为空")
        command = [sys.executable, "-X", "utf8", str(self.root / "videoDigest" / "runVideoDigest.py")]
        command += ["--url", target] if target.lower().startswith(("http://", "https://")) else ["--file", target]
        if payload.get("frames") is not None:
            command += ["--frames", str(int(payload["frames"]))]
        if payload.get("language"):
            command += ["--language", str(payload["language"])]
        result = (self.executor or ProcessManager(self.root)).run(command, cwd=self.root, timeout=3600)
        output = ((result.stdout or b"") + (result.stderr or b"")).decode("utf-8", "replace")
        report = next((line[3:].strip() for line in output.splitlines() if line.startswith("报表：")), "")
        if result.returncode or not report:
            raise RuntimeError("视频分析失败：" + output[-4000:])
        report_path = Path(report).resolve()
        allowed = (self.root / "runtime" / "reports").resolve()
        if allowed not in report_path.parents and report_path != allowed:
            raise RuntimeError("报表不在服务输出目录内")
        return {"content": [{"type": "text", "text": output[-4000:]}], "report": str(report_path)}
