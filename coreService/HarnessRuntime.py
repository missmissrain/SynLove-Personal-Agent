"""Core 的 Harness 启动装配，负责 Node 入口、附加配置与子进程环境。
参数 root 为安装根，inject_port 为注入口，web_port 为网页端口，manager 可注入共享进程管理器。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from tempfile import NamedTemporaryFile

import yaml
from yaml.nodes import MappingNode, ScalarNode, SequenceNode

from kernel.process.ProcessLaunch import console_python
from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessSpec import ProcessSpec
from coreService.TerminalToolRegistration import TerminalToolRegistration
from coreService.CoreRuntimeRegistration import CoreRuntimeRegistration


class HarnessRuntime:
    """组装并启动单个 Harness 进程。"""

    def __init__(self, root, inject_port, manager=None, *, web_port):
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
        if not child.get("DSH_DEFAULT_PROVIDER") or not child.get("DSH_DEFAULT_MODEL"):
            raise ValueError("Harness 缺少 Models 服务提供的默认模型标识")
        child.setdefault("DSH_WIRE_ZH", "0")
        return child

    def _profile_patch(self):
        """迁移已有安装生成的旧 MCP 参数，定位实际 YAML 参数并保留其他源码。"""
        path = self.root / "config/weixinDoubaoProfile.patch.yml"
        if not path.is_file():
            return path
        original = path.read_bytes()
        text = original.decode("utf-8")
        # 业务插件统一经 8830 MCP 服务；桥接器只保留 stdio 协议，不再启动旧业务端口。
        bridge = (self.root / "pluginService/service/PluginMcpBridge.py").as_posix()
        legacy = {"reminders/mcp/reminderMcp.py": "reminders", "videoDigest/mcp/videoMcp.py": "video"}
        changes = []
        document = yaml.compose(text, Loader=yaml.SafeLoader)
        for row in document.value if isinstance(document, SequenceNode) else ():
            if not isinstance(row, MappingNode):
                continue
            fields = {key.value: value for key, value in row.value}
            entries = fields.get("insert")
            for entry in entries.value if isinstance(entries, SequenceNode) else (row,):
                if not isinstance(entry, MappingNode):
                    continue
                config = next((value for key, value in entry.value if key.value == "config"), None)
                if not isinstance(config, MappingNode):
                    continue
                args = next((value for key, value in config.value if key.value == "args"), None)
                if not isinstance(args, SequenceNode) or not args.value:
                    continue
                script = args.value[0]
                if not isinstance(script, ScalarNode) or script.tag != "tag:yaml.org,2002:str":
                    continue
                target = script.value.replace("\\", "/").lower()
                service = next((name for old, name in legacy.items()
                                if target == old.lower() or target.endswith("/" + old.lower())), None)
                if not service:
                    continue
                start, end = script.start_mark.index, script.end_mark.index
                if args.flow_style:
                    changes.append((start, end, json.dumps(bridge) + ", " + json.dumps(service)))
                else:
                    newline = text.find("\n", end)
                    offset = newline + 1 if newline >= 0 else len(text)
                    eol = "\r\n" if newline > 0 and text[newline - 1] == "\r" else "\n"
                    prefix = " " * (script.start_mark.column - 2)
                    extra = prefix + "- " + json.dumps(service) + eol
                    changes.extend(((start, end, json.dumps(bridge)), (offset, offset, extra if newline >= 0 else eol + extra)))
        for start, end, replacement in sorted(set(changes), reverse=True):
            text = text[:start] + replacement + text[end:]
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
        profile = self._profile_patch()
        core_patch = CoreRuntimeRegistration(self.root, profile,
                    env.get("DSH_HOME") or self.root / "runtime/dsh").build_patch()
        remote_patch = TerminalToolRegistration(self.root, console_python(sys.executable)).build_patch()
        command = [
            node, str(entry),
            *(["--patch", str(profile)] if profile.is_file() else []),
            "--patch", str(self.root / "config" / "disabledTools.patch.yml"),
            "--patch", str(remote_patch),
            "--patch", str(core_patch),
            "--profile", "web",
            "--port", str(self.web_port),
            "--no-open",
        ]
        return self.manager.spawn(ProcessSpec("harness", command, self.backend,
                                              self._child_env(env), self.root / "runtime/harness-run.log"))

    def stop(self) -> bool:
        """回收本次装配所启动的 Harness 进程树。"""
        return self.manager.stop("harness", tree=True)
