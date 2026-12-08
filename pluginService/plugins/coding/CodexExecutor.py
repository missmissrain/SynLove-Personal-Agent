"""功能：所属编码插件的共享 CLI 执行器，固定命令、配置工作区、过滤密钥。
实现：策略从独立 JSON 读取，进程只交 ProcessManager；默认禁用执行、超时1700秒。
注册参数：root 为项目根；manager 可注入统一进程管理器，供离线测试。
"""
import json
import os
import shutil
from pathlib import Path
from kernel.process.ProcessManager import ProcessManager


class CodexExecutor:
    """统一构造两种编码 CLI 的参数并返回原生 MCP 业务结果。"""

    def __init__(self, root, manager=None):
        """root 为配置所属根目录；manager 默认首次执行时创建，发现工具不启动进程。"""
        self.root, self.manager = Path(root), manager
        path = self.root / "config/executionConfig.json"
        self.config = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}

    def execute(self, engine, args):
        """engine 为 codex/opencode；args 含 action/workspace/prompt/sessionId，失败显式报错。"""
        if engine not in ("codex", "opencode"):
            raise ValueError("未知编码引擎")
        action = args.get("action")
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
                    "isError": False}
        binary = self._binary(engine)
        cwd = str(self.root)
        if action == "run":
            if self.config.get("allowRun") is not True:
                raise ValueError("服务端尚未开启编码执行")
            cwd = self.config.get("workspaces", {}).get(args.get("workspace"))
            if not cwd:
                raise ValueError("必须指定已配置的服务端工作区别名")
            prompt = args.get("prompt", "")
            if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 100000:
                raise ValueError("prompt为空或过长")
            if engine == "codex":
                if args.get("sessionId"):
                    raise ValueError("服务端Codex续会话尚未配置；请使用新的明确任务")
                command = [binary, "exec", "--skip-git-repo-check", "--json",
                           "-s", "workspace-write", prompt.strip()]
            else:
                command = [binary, "run", "--auto", "--dir", cwd]
                if args.get("sessionId"):
                    command += ["--fork", "-s", str(args["sessionId"])]
                command += [prompt.strip()]
        elif engine == "opencode" and action in ("list_sessions", "stats"):
            command = [binary] + (["session", "list"] if action == "list_sessions" else ["stats"])
        else:
            raise ValueError("该引擎不支持此操作")
        self.manager = self.manager or ProcessManager(self.root)
        result = self.manager.run(command, cwd=cwd, env=self._environment(), timeout=1700)
        text = result.stdout.decode("utf-8", errors="replace")[-20000:]
        if result.returncode:
            text = f"编码失败，退出码{result.returncode}；" + text
        return {"content": [{"type": "text", "text": text}], "isError": result.returncode != 0}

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
    def _environment():
        """无参数。返回剔除敏感变量的子进程环境。"""
        return {key: value for key, value in os.environ.items()
                if not any(word in key.upper() for word in ("KEY", "SECRET", "TOKEN", "PASSWORD"))}

    def execute_task(self, settings, prompt, work=None, timeout=None):
        """settings 为内部路由配置；prompt/work/timeout 为隔离维护任务参数。"""
        from pluginService.plugins.coding.CodingJobRouter import CodingJobRouter
        return CodingJobRouter(self.root, settings).execute_task(prompt, work, timeout)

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
            command, cwd=work, env=self._environment(), timeout=int(timeout or 1800))
        text = (result.stdout + result.stderr).decode('utf-8', 'replace')[-20000:]
        return result.returncode == 0, text.strip()
