"""功能：统一承载 Codex 与 OpenCode 异步编码任务的生命周期。

实现：持久化 jobId、幂等启动、状态查询、取消、超时终止、源码包安全解压和结果校验；
具体 CLI 命令由子类策略提供，避免两个引擎复制任务协议。
注册参数：root 为终端运行目录；engine 为 codex 或 opencode；最长任务 3600 秒。
"""
import hashlib
import json
import os
import re
import sys
import time
import zipfile
from pathlib import Path
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from kernel.process.ProcessLaunch import run_hidden, spawn_quiet, spawn_hidden, spawn_with_input


class CodingJob:
    """编码任务的唯一生命周期实现。"""

    def __init__(self, root, engine):
        """root 为终端运行目录；engine 选择命令策略，不改变任务协议。"""
        if engine not in ("codex", "opencode"):
            raise ValueError("未知编码引擎")
        self.root = Path(root).resolve() / (engine + "Jobs")
        self.engine = engine

    def save_state(self, folder, state):
        """folder 为任务目录；state 为状态对象；原子写入状态文件。"""
        temp = folder / "state.tmp"
        temp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, folder / "state.json")

    def _validate_request(self, args):
        """校验任务参数并返回规范化的提示词与超时秒数。"""
        prompt, timeout = args.get("prompt"), args.get("timeoutSec", 900)
        if not isinstance(prompt, str) or not 1 <= len(prompt) <= 32000:
            raise ValueError(self.engine + "提示词超限")
        if type(timeout) is not int or not 30 <= timeout <= 3600:
            raise ValueError(self.engine + "超时参数无效")
        return prompt, timeout

    def run_request(self, args):
        """args 含 action/jobId/prompt/timeoutSec/archive；启动幂等且查询不重放。"""
        ident = args.get("jobId", "")
        if not re.fullmatch("[a-f0-9]{32}", ident):
            raise ValueError("任务ID无效")
        folder = self.root / ident
        action = args.get("action")
        if action in ("status", "cancel"):
            state_file = folder / "state.json"
            if not state_file.is_file():
                raise FileNotFoundError("任务不存在")
            state = json.loads(state_file.read_text(encoding="utf-8"))
            marker = folder / "cancel"
            if action == "cancel" and state["state"] in ("queued", "running"):
                marker.touch()
                state = json.loads(state_file.read_text(encoding="utf-8"))
            if state["state"] in ("queued", "running") and marker.exists():
                state["state"] = "cancelling"
            return {"ok": True, **state}
        if action != "start":
            raise ValueError("未知" + self.engine + "动作")
        if folder.exists():
            return {"ok": True, **json.loads((folder / "state.json").read_text(encoding="utf-8"))}
        self._validate_request(args)
        folder.mkdir(parents=True)
        (folder / "request.json").write_text(json.dumps(args, ensure_ascii=False), encoding="utf-8")
        state = {"jobId": ident, "state": "queued", "directory": str(folder)}
        self.save_state(folder, state)
        child = spawn_quiet(
            [sys.executable, "-X", "utf8", str(Path(__file__).resolve()),
             "--root", str(self.root.parent), "--engine", self.engine, "--job", ident],
        )
        return {"ok": True, **state, "launcherPid": child.pid}

    def _extract_archive(self, archive, work):
        """archive 为源码 ZIP；安全校验路径、文件数和总大小后解压。"""
        if not archive:
            return
        with zipfile.ZipFile(archive) as reader:
            infos = reader.infolist()
            if len(infos) > 10000 or sum(i.file_size for i in infos) > 100 * 1024 * 1024:
                raise ValueError("源码包超过预算")
            for info in infos:
                name = info.filename.replace("\\", "/")
                if name.startswith("/") or ":" in name or ".." in Path(name).parts or ".git" in Path(name).parts:
                    raise ValueError("源码包路径无效")
            reader.extractall(work)
        for command in (["init", "-q"], ["add", "."],
                        ["-c", "user.name=SynLove", "-c", "user.email=maintenance@localhost",
                         "commit", "-qm", "Isolated source baseline"]):
            run_hidden(["git", *command], cwd=work, capture_output=True, check=True, timeout=90)

    def _command(self, args, work, output):
        """根据引擎构造 CLI 命令、工作目录和环境变量。"""
        if self.engine == "codex":
            from kernel.terminal.runtime.software.SoftwareLocator import SoftwareLocator
            rows = SoftwareLocator().find_software("codex")["candidates"]
            paths = [r["path"] for r in rows if Path(r["path"]).name.lower() == "codex.exe"
                     and r["source"] != "registry:Uninstall"]
            if not paths:
                raise RuntimeError("找不到Codex CLI，请先通过软件定位核实")
            command = [paths[0], "exec", "--skip-git-repo-check", "-s",
                       "workspace-write" if args.get("archive") else "read-only", "-C", str(work),
                       "--output-last-message", str(output), args["prompt"]]
            return command, None
        cli = os.environ.get("SYNLOVE_OPENCODE") or r"E:\project_make\nodejs\node_global\opencode.CMD"
        env = dict(os.environ)
        env["OPENCODE_CONFIG"] = os.environ.get("SYNLOVE_OPENCODE_CONFIG") or r"C:\Users\Public\opencode-workbuddy.json"
        return ["cmd", "/c", cli, "run", "--auto"], env

    def execute_job(self, ident):
        """ident 为已登记任务；执行引擎策略并保存最终结果、补丁或失败原因。"""
        folder = self.root / ident
        args = json.loads((folder / "request.json").read_text(encoding="utf-8"))
        state = {"jobId": ident, "state": "running", "startedAt": time.time()}
        self.save_state(folder, state)
        child = None
        try:
            work = folder / "source"
            work.mkdir()
            self._extract_archive(args.get("archive"), work)
            output = folder / "result.txt"
            command, env = self._command(args, work, output)
            log_path = folder / (self.engine + ".log")
            marker = folder / "cancel"
            if marker.exists():
                state.update(state="cancelled", finishedAt=time.time())
                self.save_state(folder, state)
                return
            with log_path.open("w", encoding="utf-8") as log:
                launcher = spawn_with_input if self.engine == "opencode" else spawn_hidden
                child = launcher(command, cwd=work, stdout=log, stderr=log,
                                 text=self.engine == "opencode",
                                 encoding="utf-8" if self.engine == "opencode" else None, env=env)
                if self.engine == "opencode":
                    child.stdin.write(args["prompt"])
                    child.stdin.close()
                deadline = time.monotonic() + args.get("timeoutSec", 900)
                while child.poll() is None:
                    cancelled = marker.exists()
                    if time.monotonic() >= deadline or cancelled:
                        run_hidden(["taskkill", "/PID", str(child.pid), "/T", "/F"],
                                   capture_output=True, timeout=20)
                        child.wait(timeout=20)
                        if cancelled:
                            state.update(state="cancelled", finishedAt=time.time())
                            self.save_state(folder, state)
                            return
                        raise TimeoutError(self.engine + "任务超时")
                    time.sleep(1)
            if child.returncode:
                raise RuntimeError(self.engine + "退出码：" + str(child.returncode))
            if self.engine == "opencode":
                output.write_text(log_path.read_text(encoding="utf-8", errors="replace")[-20000:], encoding="utf-8")
            if not output.is_file():
                raise RuntimeError("编码器未生成结果")
            state.update({"state": "done", "resultPath": str(output), "resultBytes": output.stat().st_size,
                          "resultSha256": hashlib.sha256(output.read_bytes()).hexdigest()})
            if args.get("archive"):
                run_hidden(["git", "add", "-N", "."], cwd=work, check=True,
                           capture_output=True, timeout=30)
                result = run_hidden(["git", "diff", "HEAD", "--binary"], cwd=work,
                                    capture_output=True, timeout=30)
                patch = result.stdout
                if len(patch) > 2 * 1024 * 1024:
                    raise ValueError("补丁超过预算")
                file = folder / "changes.patch"
                file.write_bytes(patch)
                state.update({"patchPath": str(file), "patchBytes": len(patch),
                              "patchSha256": hashlib.sha256(patch).hexdigest()})
        except Exception as error:
            state.update({"state": "failed", "error": str(error)[:500]})
        state["finishedAt"] = time.time()
        self.save_state(folder, state)


def main():
    """后台入口；root、engine、job 为持久化任务参数。"""
    parser = __import__("argparse").ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--engine", choices=("codex", "opencode"), required=True)
    parser.add_argument("--job", required=True)
    args = parser.parse_args()
    CodingJob(args.root, args.engine).execute_job(args.job)


if __name__ == "__main__":
    main()
