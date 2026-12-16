"""功能：所属编码插件的共享 CLI 执行器，固定命令、配置工作区、过滤密钥。
实现：策略从独立 JSON 读取，进程只交 ProcessManager；默认禁用执行、超时1700秒。
注册参数：root 为项目根；manager 可注入统一进程管理器，供离线测试。
"""
import json
import os
import re
import shutil
from pathlib import Path
from kernel.process.ProcessManager import ProcessManager
from kernel.registry.ServiceCatalog import ServiceCatalog
from pluginService.plugins.coding.CodexRunOutput import CodexRunOutput
from pluginService.plugins.coding.CodingSessionCatalog import CodingSessionCatalog
from pluginService.plugins.coding.OpenCodeCommand import OpenCodeCommand


class CodexExecutor:
    """统一构造两种编码 CLI 的参数并返回原生 MCP 业务结果。"""

    def __init__(self, root, manager=None):
        """root 为配置所属根目录；manager 默认首次执行时创建，发现工具不启动进程。"""
        self.root, self.manager = Path(root), manager
        self.interactive = None
        self.opencode_command = None
        path = self.root / "config/executionConfig.json"
        self.config = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}

    def execute(self, engine, args):
        """engine 为 codex/opencode；args 含 action/workspace/prompt/sessionId，失败显式报错。"""
        if engine not in ("codex", "opencode"):
            raise ValueError("未知编码引擎")
        action = args.get("action")
        if action in ("sessions", "messages"):
            if engine == "codex":
                from pluginService.plugins.coding.CodexSessionSnapshot import CodexSessionSnapshot
                snapshot = CodexSessionSnapshot()
            else:
                from pluginService.plugins.coding.OpenCodeSessionSnapshot import OpenCodeSessionSnapshot
                snapshot = OpenCodeSessionSnapshot()
            value = ({"ok": True, "text": "", "items": snapshot.sessions(args.get("limit", 8))}
                     if action == "sessions" else
                     {"ok": True, "text": "", "result": snapshot.messages(
                         str(args.get("sessionId") or ""), args.get("limit", 12))})
            return {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}],
                    "structuredContent": value, "isError": False}
        if action == "recent_completed":
            if engine == "codex":
                from pluginService.plugins.coding.CodexSessionSnapshot import CodexSessionSnapshot
                items = CodexSessionSnapshot().recent(args.get("limit", 8), args.get("summaryLimit", 1800))
            else:
                from pluginService.plugins.coding.OpenCodeSessionSnapshot import OpenCodeSessionSnapshot
                items = OpenCodeSessionSnapshot().recent(args.get("limit", 10), args.get("summaryLimit", 1800))
            value = {"ok": True, "text": "", "items": items}
            return {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}],
                    "structuredContent": value, "isError": False}
        if action in ("interactive_start", "interactive_status", "interactive_cancel"):
            from pluginService.plugins.coding.CodingInteractiveJob import CodingInteractiveJob
            self.interactive = self.interactive or CodingInteractiveJob(self.root, self)
            if action == "interactive_start":
                try:
                    value = self.interactive.start(engine, args)
                except (ValueError, RuntimeError, OSError) as error:
                    value = {"ok": False, "state": "rejected", "jobId": args.get("jobId"),
                             "text": str(error)[:400]}
            elif action == "interactive_status":
                value = self.interactive.status(args.get("jobId"))
            else:
                value = self.interactive.cancel(args.get("jobId"), engine)
            return {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}],
                    "structuredContent": value, "isError": False}
        if action in ("cancel", "start", "status"):
            from pluginService.plugins.coding.CodingJobRouter import CodingJobRouter
            job_id = args.get("jobId")
            settings = self.config.get("dispatch") or self.config
            router = CodingJobRouter(self.root, {**settings, "engine": engine})
            if action == "cancel":
                value = router.cancel_task(job_id, engine)
            elif action == "status":
                value = router.status_task(job_id)
            else:
                if self.config.get("allowRun") is not True:
                    raise ValueError("服务端尚未开启编码执行")
                workspace = self.config.get("workspaces", {}).get(args.get("workspace"))
                if not workspace:
                    raise ValueError("必须指定已配置的服务端工作区别名")
                prompt = args.get("prompt", "")
                if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 100000:
                    raise ValueError("prompt为空或过长")
                value = router.start_task(prompt.strip(), workspace, args.get("timeoutSec"))
            return {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}],
                    "structuredContent": value, "isError": False}
        if engine == "codex" and action == "list_sessions":
            value = CodingSessionCatalog().codex_sessions(args.get("limit", 10))
            return {"content": [{"type": "text", "text": value}], "structuredContent": {"ok": True, "text": value},
                    "isError": False}
        if action in ("run", "resume"):
            command, cwd = self.build_command(engine, args)
        elif engine == "opencode" and action in ("list_sessions", "stats", "export"):
            binary = self._binary(engine)
            cwd = str(self.root)
            cwd = self._workspace(args.get("workspace")) if args.get("workspace") else cwd
            if action == "export" and not args.get("sessionId"):
                raise ValueError("导出会话必须提供会话ID")
            command = [binary] + ({"list_sessions": ["session", "list"], "stats": ["stats"],
                                   "export": ["export", str(args.get("sessionId"))]}[action])
            command = self._adapt_opencode(command, "")
        else:
            raise ValueError("该引擎不支持此操作")
        result = self._run(command, cwd, min(3600, max(30, int(args.get("timeoutSec") or 1700))),
                           engine=engine)
        text = (result.stdout + result.stderr).decode("utf-8", errors="replace")[-20000:]
        text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text)
        _, _, error = CodexRunOutput.parse(result.stdout.decode("utf-8", errors="replace")) \
            if engine == "codex" else (None, None, None)
        if result.returncode:
            text = f"编码失败，退出码{result.returncode}；" + text
        elif error:
            text = error + "\n" + text
        ok = result.returncode == 0 and error is None
        return {"content": [{"type": "text", "text": text}],
                "structuredContent": {"ok": ok, "text": text}, "isError": not ok}

    def build_command(self, engine, args):
        """engine/args 为编码引擎及 run/resume 参数；返回唯一 CLI 命令与已登记工作区。"""
        if self.config.get("allowRun") is not True:
            raise ValueError("服务端尚未开启编码执行")
        binary = self._binary(engine)
        cwd = self._workspace(args.get("workspace"))
        prompt = args.get("prompt", "")
        if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 100000:
            raise ValueError("prompt为空或过长")
        action = args.get("action")
        if action not in ("run", "resume"):
            raise ValueError("编码任务动作无效")
        session = args.get("sessionId")
        if engine == "codex":
            if action == "resume" and not session:
                raise ValueError("续会话必须提供完整会话ID或 last")
            if action == "run" and session:
                raise ValueError("新任务不接受会话ID，请使用 resume")
            target = (["resume", "--last" if session == "last" else str(session)]
                      if action == "resume" else [])
            # 沙箱参数由 exec 解析，放在 resume 子命令后会被原生 CLI 拒绝。
            return ([binary, "exec", "--skip-git-repo-check", "--json",
                     "-s", "workspace-write", *target, prompt.strip()], cwd)
        if engine != "opencode":
            raise ValueError("未知编码引擎")
        if action == "resume" and not session:
            raise ValueError("续会话必须提供会话ID")
        attach = ServiceCatalog(root=self.root).get_service("opencode")["baseURL"]
        command = [binary, "run", "--auto", "--attach", attach, "--dir", cwd]
        if session:
            listed = self._run([binary, "session", "list"], cwd, 20, engine=engine)
            if listed.returncode or not CodingSessionCatalog.listed(
                    listed.stdout.decode("utf-8", "replace"), str(session)):
                raise ValueError("所选工作区没有该 OpenCode 会话")
            command += ["--fork", "-s", str(session)]
        if args.get("model"):
            command += ["-m", str(args["model"])]
        return self._adapt_opencode(command + [prompt.strip()], attach), cwd

    def _adapt_opencode(self, command, server):
        """command/server 为 OpenCode 命令和目录地址；按 CLI 主版本转换旧新参数。"""
        self.manager = self.manager or ProcessManager(self.root)
        self.opencode_command = self.opencode_command or OpenCodeCommand(self.manager)
        return self.opencode_command.adapt_args(command[0], command, server, self._environment())

    def _workspace(self, name):
        """name 为工作区别名或其已登记绝对路径；返回配置中唯一匹配的工作目录。"""
        spaces = self.config.get("workspaces") or {}
        path = spaces.get(name)
        if path is None:
            matches = [value for value in spaces.values() if isinstance(value, str) and
                       os.path.normcase(os.path.abspath(value)) == os.path.normcase(os.path.abspath(str(name)))]
            path = matches[0] if len(matches) == 1 else None
        if not path:
            raise ValueError("必须指定已配置的服务端工作区别名")
        return str(path)

    def _run(self, command, cwd, timeout, engine=None):
        """command/cwd/timeout 为编码命令、目录和秒级时限，engine 决定进程鉴权环境。"""
        self.manager = self.manager or ProcessManager(self.root)
        return self.manager.run(command, cwd=cwd, env=self._environment(engine), timeout=timeout)

    def close(self):
        """无参数；关闭插件持有的交互任务，不影响其他编码进程。"""
        if self.interactive is not None:
            self.interactive.close()

    def version_ready(self):
        """无参数。用编码插件实际选择的 Codex 程序执行固定版本查询。"""
        binary = self._binary("codex")
        manager = self.manager or ProcessManager(self.root)
        result = manager.run([binary, "--version"], env=self._environment(), timeout=3)
        return result.returncode == 0 and b"codex" in result.stdout.lower()

    def _binary(self, engine):
        """engine 为编码引擎名。按插件配置选择原生程序。"""
        binary = self.config.get("binaries", {}).get(engine) or shutil.which(engine)
        if not binary:
            raise RuntimeError(engine + "未安装或未配置")
        if os.name == "nt" and str(binary).lower().endswith((".cmd", ".bat", ".ps1")):
            raise ValueError("服务端请配置原生可执行文件，禁止Shell包装器")
        return binary

    @staticmethod
    def _environment(engine=None):
        """engine 为调用引擎，只有 OpenCode 继承其服务密码，其他敏感变量一律剔除。"""
        return {key: value for key, value in os.environ.items()
                if (engine == "opencode" and key.upper() == "OPENCODE_PASSWORD")
                or not any(word in key.upper() for word in ("KEY", "SECRET", "TOKEN", "PASSWORD"))}

    def start_task(self, settings, prompt, work=None, timeout=None):
        """settings/prompt/work/timeout 为内部任务参数；持久提交并立即返回任务 ID。"""
        from pluginService.plugins.coding.CodingJobRouter import CodingJobRouter
        return CodingJobRouter(self.root, settings).start_task(prompt, work, timeout)

    def status_task(self, settings, job_id):
        """settings/job_id 为路由设置和持久任务 ID；查询原设备状态。"""
        from pluginService.plugins.coding.CodingJobRouter import CodingJobRouter
        return CodingJobRouter(self.root, settings).status_task(job_id)

    def result_task(self, settings, job_id, with_patch=False):
        """settings/job_id/with_patch 为任务定位和补丁开关；领取校验后的产物。"""
        from pluginService.plugins.coding.CodingJobRouter import CodingJobRouter
        return CodingJobRouter(self.root, settings).result_task(job_id, with_patch)

    def cancel_task(self, settings, job_id):
        """settings/job_id 为任务路由配置及 ID；按持久回执请求原设备取消。"""
        from pluginService.plugins.coding.CodingJobRouter import CodingJobRouter
        return CodingJobRouter(self.root, settings).cancel_task(job_id)

    def execute_repair(self, engine, prompt, cwd=None, timeout=None):
        """engine为codex/opencode，prompt为内部修复提示词，cwd为受管工作区；返回兼容的(ok,text)。"""
        if engine not in ('codex', 'opencode'):
            raise ValueError('未知编码引擎')
        try:
            binary = self._binary(engine)
        except (RuntimeError, ValueError) as error:
            return False, str(error)
        work = str(cwd or self.root)
        if engine == 'codex':
            command = [binary, 'exec', '--skip-git-repo-check', '-s', 'danger-full-access',
                       '-C', work, prompt]
        else:
            command = [binary, 'run', '--auto', '--dir', work, prompt]
        result = (self.manager or ProcessManager(self.root)).run(
            command, cwd=work, env=self._environment(engine), timeout=int(timeout or 1800))
        text = (result.stdout + result.stderr).decode('utf-8', 'replace')[-20000:]
        return result.returncode == 0, text.strip()
