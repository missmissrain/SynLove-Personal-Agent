"""Core 的 Harness 启动装配，负责 Node 入口、附加配置与子进程环境。
参数 root 为安装根，inject_port 为注入口，web_port 为网页端口（默认 3080），manager 可注入共享进程管理器。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from tempfile import NamedTemporaryFile

from kernel.process.ProcessLaunch import console_python
from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessSpec import ProcessSpec
from remoteControl.RemoteControlRegistration import RemoteControlRegistration


class HarnessRuntime:
    """组装并启动单个 Harness 进程。"""

    def __init__(self, root, inject_port, manager=None, *, web_port=3080):
        """root 决定配置位置，inject_port 是调试端口，web_port 是网页端口，manager 管理进程句柄。"""
        self.root = root
        self.backend = root / "backend"
        self.inject_port = inject_port
        self.web_port = web_port
        self.manager = manager if manager is not None else ProcessManager(root)

    def _child_env(self, env: dict[str, str]) -> dict[str, str]:
        """参数 env：启动器已合并好的环境；补齐 Harness 子进程必需的非机密默认值。

        一律用 setdefault：调用方显式设置的值优先，绝不覆盖。
        """
        child = dict(env)
        child.setdefault("DSH_WEIXIN_WORKSPACE", str(self.root))
        child.setdefault("DSH_WEIXIN_STATE_FILE", str(self.root / "runtime" / "weixin-route-state.json"))
        child.setdefault("DSH_WEIXIN_INJECT_PORT", str(self.inject_port))
        child.setdefault("DSH_WEIXIN_DEBUG_LOG", str(self.root / "runtime" / "weixin-debug.log"))
        child.setdefault("DSH_WEIXIN_PROBE_LOG", str(self.root / "runtime" / "weixin-probe.log"))
        child.setdefault("WEIXIN_ILINK_BASE_URL", "https://ilinkai.weixin.qq.com")
        child.setdefault("WEIXIN_ILINK_CDN_BASE_URL", "https://novac2c.cdn.weixin.qq.com/c2c")
        child.setdefault("DSH_DEFAULT_PROVIDER", "volcengine")
        child.setdefault("DSH_DEFAULT_MODEL", "doubao-seed-2-1-pro-260628")
        child.setdefault("DSH_WIRE_ZH", "0")
        return child

    def _profile_patch(self):
        """迁移已有安装生成的旧 MCP 参数，只改匹配的参数行。"""
        path = self.root / "config/weixinDoubaoProfile.patch.yml"
        if not path.is_file():
            return path
        original = path.read_bytes()
        text = original.decode("utf-8")
        bridge = (self.root / "microServices/ServiceMcpBridge.py").as_posix()
        for legacy, service in (("reminders/mcp/reminderMcp.py", "reminders"),
                                ("videoDigest/mcp/videoMcp.py", "video")):
            suffix = re.escape(legacy).replace("/", r"[/\\]+")
            pattern = r"""(?m)^([ \t]*args:[ \t]*)\[[ \t]*(["'])(?:[^\r\n]*[/\\])?""" + suffix + r"""\2[ \t]*\]"""
            text = re.sub(pattern, lambda match: match[1] + json.dumps([bridge, service]), text)
        if text.encode("utf-8") != original:
            with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                temporary = stream.name
                stream.write(text.encode("utf-8"))
            try:
                os.replace(temporary, path)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
        return path

    def start(self, env: dict[str, str]):
        """参数 env：已合并的完整环境；启动 DeepSeek Harness（静默无窗口，日志进 runtime/harness-run.log）。"""
        node = os.environ.get("CONSOLE_NODE") or shutil.which("node") or "node"
        entry = self.backend / "apps" / "cli" / "lib" / "bin.js"
        remote_patch = RemoteControlRegistration(self.root, console_python(sys.executable)).build_patch()
        command = [
            node, str(entry),
            "--patch", str(self._profile_patch()),
            "--patch", str(self.root / "config" / "disabledTools.patch.yml"),
            "--patch", str(remote_patch),
            "--profile", "web",
            "--port", str(self.web_port),
            "--no-open",
        ]
        return self.manager.spawn(ProcessSpec("harness", command, self.backend,
                                              self._child_env(env), self.root / "runtime/harness-run.log"))

    def stop(self) -> bool:
        """回收本次装配所启动的 Harness 进程树。"""
        return self.manager.stop("harness", tree=True)
