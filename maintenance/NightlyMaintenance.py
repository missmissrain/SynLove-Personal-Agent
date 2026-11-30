"""夜间维护调度器：按私有配置轮询仓库，独立调用Codex，验证后提交到独立分支并发送QQ回执。

参数root为主仓库；config为私有JSON。默认每3天维护全部登记仓库、单仓库900秒。
流程：隔离快照 → Codex 改代码 → 验收 → 提交 auto/iter/<轮次> 分支 → QQ 汇报并询问是否更新实例。
主人确认后由 tools/ApplyIteration.py 落到生产、提交 main 并推送 GitHub。
超时杀死本轮进程树并保留隔离区；不自动重试未知结果，不接触模型和运行凭据。
"""
import json
import os
import sqlite3
import subprocess
import sys
import time
import ast
from datetime import date
from pathlib import Path

from tools.RuntimeTelemetry import RuntimeTelemetry

from maintenance.IterationBranch import IterationBranch
from maintenance.RepositoryWorkspace import RepositoryWorkspace
from maintenance.SoftwareCommandResolver import SoftwareCommandResolver
from skills.store.durableFile import durableFile
from skills.store.runLock import runLock
from tools.LogRedactor import LogRedactor


class NightlyMaintenance:
    """独立于聊天进程的有界维护流水线。"""

    def __init__(self, root, config):
        """root为主仓库，config为已明确登记仓库与测试命令的JSON路径。"""
        self.root = Path(root)
        self.config = json.loads(Path(config).read_text(encoding="utf-8-sig"))
        self.home = self.root / "runtime/nightlyMaintenance"
        for row in self.config.get("repositories", []):
            raw = str(row.get("path") or "")
            if raw:
                row["path"] = str((self.root / raw).resolve())
        self.writer = durableFile()
        # 自迭代默认工作区：项目根目录 fork/，存放各 GitHub 库最新代码
        self.fork = self.root / "fork"

    def run_process(self, args, cwd, timeout, log):
        """args为参数数组，cwd为隔离区，timeout为秒，log为私有日志；超时终止整棵进程树。"""
        with Path(log).open("w", encoding="utf-8") as output:
            child = subprocess.Popen(args, cwd=cwd, stdin=subprocess.DEVNULL, stdout=output,
                                     stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                return child.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(child.pid), "/T", "/F"],
                                   capture_output=True, timeout=20, creationflags=0x08000000)
                else:
                    child.kill()
                child.wait(timeout=20)
                raise RuntimeError("维护任务超时，已终止本轮，补丁未应用")

    def busy_state(self):
        """检查主系统活跃任务；有后台任务时整轮推迟，避免维护争抢资源。"""
        path = self.root / "runtime/agentTasks/taskStore.sqlite"
        if not path.exists():
            return False
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5) as db:
            return db.execute("SELECT count(*) FROM agentTasks WHERE state IN ('queued','running','cancelling')").fetchone()[0] > 0

    def git(self, repo, *args, timeout=600):
        """repo为工作区，args为Git参数；在指定目录执行并返回输出。"""
        done = subprocess.run(["git", "-C", str(repo)] + list(args), capture_output=True,
                              check=True, timeout=timeout,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return done.stdout.decode("utf-8", "replace")

    def fork_repo(self, name):
        """name为配置里的仓库名；返回 fork/ 下已同步到 origin/main 的干净工作区。"""
        mapping = {"personalAgent": "personal-agent", "backendService": "backend-service",
                   "terminalConnection": "terminal-pc", "remoteControl": "remote-control"}
        pool = {"personal-agent": "personal-agent", "backend-service": "backend-service",
                "terminal-pc": "terminal-pc", "remote-control": "remote-control"}
        key = mapping.get(name, name)
        path = self.fork / key
        if not (path / ".git").is_dir():
            raise RuntimeError("fork 工作区不存在：" + str(path))
        try:
            self.git(path, "fetch", "--quiet", "origin")
            self.git(path, "reset", "--hard", "origin/main")
        except Exception as error:
            print("  fork 同步失败，使用现有副本：", type(error).__name__, flush=True)
            self.git(path, "reset", "--hard", "HEAD")
        self.git(path, "clean", "-fdq")
        return path

    def run_repository(self, row, folder, codex, round_id):
        """row为单仓库配置，folder为本轮输出目录；在 fork 工作区用 Codex 改动，不建分支。"""
        folder.mkdir(parents=True, exist_ok=False)
        work = self.fork_repo(row["name"])
        baseline = self.git(work, "rev-parse", "HEAD").strip()
        prompt = (self.root / "prompts/NightlyMaintenance.md").read_text(encoding="utf-8")
        evidence = self.home / "recentEvidence.txt"
        text = evidence.read_text(encoding="utf-8") if evidence.exists() else "本轮没有新增运行证据，检查明显缺陷；没有可靠问题就不改。"
        prompt += "\n仓库：" + row["name"] + "\n近期脱敏证据：\n" + text[:3000]
        prompt += "\n\n本轮约束：最多修改 1 个文件；先看 README 与给定证据，不要遍历整仓；没有可靠问题就回复 Nothing to change 并保持文件不变。\n"
        telemetry = RuntimeTelemetry(self.root, hours=72).build()
        if telemetry:
            prompt += "\n\n" + telemetry
        checks = row.get("checks", [])
        if not checks:
            raise RuntimeError("仓库没有登记验收命令，不允许自动维护")
        from pluginService.plugins.coding.CodexExecutor import CodexExecutor
        try:
            settings = self.config.get("execution", {})
            result = CodexExecutor(self.root).execute_task(
                settings, prompt, work, int(settings.get("timeoutSec", row.get("timeoutSec", 900))))
            if result.get("patch"):
                received = folder / "received.patch"
                received.write_bytes(result["patch"])
                self.git(work, "apply", "--check", str(received.resolve()))
                self.git(work, "apply", str(received.resolve()))
            self.git(work, "add", "-A")
            names = [name for name in self.git(work, "diff", "--cached", "--name-only").splitlines() if name]
            from maintenance.RepositoryWorkspace import RepositoryWorkspace
            rejected = [name for name in names if not RepositoryWorkspace.allowed_path(name)]
            if rejected:
                raise RuntimeError("本轮改动包含禁止修改的文件：" + "、".join(rejected[:5]))
            if not names:
                return {"name": row["name"], "state": "unchanged"}
            if len(names) > 20:
                raise RuntimeError("单轮维护改动超过20个文件，保留 fork 工作区供人工审阅")
            for name in names:
                path = work / name
                if not path.is_file():
                    raise RuntimeError("改动文件不存在：" + name)
                if path.suffix == ".py":
                    ast.parse(path.read_text(encoding="utf-8-sig"), filename=name)
                elif path.suffix == ".json":
                    json.loads(path.read_text(encoding="utf-8-sig"))
            patch_bytes = subprocess.run(["git", "-C", str(work), "diff", "--cached", "--binary"],
                                          capture_output=True, check=True, timeout=300).stdout
            if len(patch_bytes) > 2 * 1024 * 1024:
                raise RuntimeError("维护补丁超过2MiB，需要人工审阅")
            (folder / "changes.patch").write_bytes(patch_bytes)
            effective = list(checks)
            for scope in row.get("scopeChecks", []):
                prefix = str(scope.get("prefix") or "")
                if prefix == "" or not any(name.startswith(prefix) for name in names):
                    continue
                for command in scope.get("checks", []):
                    if command not in effective:
                        effective.append(command)
            for index, command in enumerate(effective):
                expanded = [str(part).replace("{python}", sys.executable)
                            .replace("{source}", str(work)).replace("{root}", str(self.root))
                            for part in command]
                if self.run_process(expanded, work, 300, folder / ("check%d.log" % index)) != 0:
                    raise RuntimeError("维护补丁未通过验收，未生成待确认轮次")
            summary = result["text"].strip().splitlines()
            headline = next((line.strip() for line in summary if line.strip()), "")[:300]
            return {"name": row["name"], "state": "patch_ready", "files": names,
                    "headline": headline, "device": result["device"], "jobId": result["jobId"],
                    "fork": str(work)}
        finally:
            try:
                self.git(work, "reset", "--hard", baseline)
                self.git(work, "clean", "-fdq")
            except Exception as error:
                print("  fork 清理失败：", type(error).__name__, flush=True)

    def build_report(self, round_id, results):
        """round_id为轮次，results为逐仓库结果；返回给主人看的变更摘要与待确认记录。"""
        lines = []
        changed = []
        for row in results:
            if row.get("state") in ("branch_ready", "patch_ready"):
                changed.append(row)
                files = row.get("files") or []
                lines.append("· %s：%d 个文件（%s）" % (row["name"], len(files),
                                                     "、".join(files[:3]) + ("…" if len(files) > 3 else "")))
                if row.get("headline"):
                    lines.append("  改了什么：" + row["headline"])
            elif row.get("state") == "failed":
                lines.append("· %s：失败（%s）" % (row["name"], str(row.get("error"))[:60]))
            elif row.get("state") == "unchanged":
                lines.append("· %s：无需改动" % row["name"])
        if not changed:
            return {"round": round_id, "changed": [], "text": "本轮没有改动：" + "；".join(lines)}
        text = ("本轮自迭代完成，已在 fork 工作区生成待确认补丁，生产代码没动。\n" +
                "\n".join(lines) +
                "\n\n要更新实例吗？回复「更新实例」我就合并、推 GitHub 并重启；回「不要」我就丢弃这些分支。")
        return {"round": round_id, "changed": changed, "text": text}

    def run_once(self, check_only=False):
        """check_only只验证配置、路径和CLI；正式运行持久锁、每日一次，错误逐仓库记录。"""
        codex = "device-routed-codex"
        if not self.config.get("enabled", True):
            return {"ok": True, "skipped": "disabled"}
        repos = [row for row in self.config.get("repositories", []) if row.get("enabled", True)]
        if not repos:
            raise RuntimeError("未登记维护仓库")
        for row in repos:
            if not Path(row["path"]).is_dir() or not row.get("checks"):
                raise RuntimeError("仓库路径或验收命令缺失：" + row["name"])
        if check_only:
            return {"ok": True, "repositories": [r["name"] for r in repos], "cli": codex}
        self.home.mkdir(parents=True, exist_ok=True)
        lock = runLock(self.home / "run.lock", stale_seconds=4 * 3600)
        if not lock.acquire():
            return {"ok": True, "skipped": "locked"}
        try:
            state_path = self.home / "state.json"
            state = self.writer.read_json(state_path)
            today = time.strftime("%Y-%m-%d")
            # 审批闸门优先于间隔：上一轮没确认就绝不开新一轮。
            pending_path = self.home / "pending.json"
            if pending_path.is_file():
                try:
                    pending = json.loads(pending_path.read_text(encoding="utf-8-sig"))
                except Exception:
                    pending = {}
                return {"ok": True, "skipped": "pending_approval",
                        "pendingRound": pending.get("round", "")}
            interval_days = max(1, int(self.config.get("intervalDays", 3)))
            last_run = state.get("lastRunDay") or state.get("lastDay")
            if last_run:
                elapsed = (date.fromisoformat(today) - date.fromisoformat(last_run)).days
                if elapsed < interval_days:
                    return {"ok": True, "skipped": "interval", "nextAfterDays": interval_days - elapsed}
            if self.busy_state():
                return {"ok": True, "skipped": "already_ran_or_busy"}
            state["lastRunDay"] = today
            if not self.writer.write_text(state_path, json.dumps(state)):
                raise RuntimeError("无法持久化本轮维护标记，停止避免重复执行")
            # 从会话与运行日志提取脱敏证据，不给Codex整个私人聊天库或配置目录。
            from skills.review.transcriptBuilder import transcriptBuilder, find_session_root
            source = find_session_root(self.root / "runtime/dsh/sessions", self.root)
            since = state.get("evidenceSince", int(time.time() * 1000) - 86400000)
            material = transcriptBuilder(source).build(since, int(time.time() * 1000), 14000) if source else {}
            logs = []
            for name in ("skill-review.log", "coderepair.log"):
                file = self.root / "runtime" / name
                if file.exists():
                    with file.open("rb") as stream:
                        stream.seek(max(0, file.stat().st_size - 6000))
                        logs.append(stream.read().decode("utf-8", "replace"))
            self.writer.write_text(self.home / "recentEvidence.txt", LogRedactor.redact_text(
                material.get("text", "") + "\n" + "\n".join(logs)))
            run = self.home / time.strftime("%Y%m%d-%H%M%S")
            round_id = run.name
            results = []
            start = int(state.get("nextRepository", 0))
            configured_limit = int(self.config.get("maxRepositoriesPerRun", 0))
            limit = len(repos) if configured_limit <= 0 else min(len(repos), configured_limit)
            for offset in range(limit):
                row = repos[(start + offset) % len(repos)]
                try:
                    results.append(self.run_repository(row, run / row["name"], codex, round_id))
                except Exception as error:
                    results.append({"name": row["name"], "state": "failed", "error": LogRedactor.redact_text(str(error))})
            state.update({"nextRepository": (start + limit) % max(1, len(repos)), "results": results,
                          "evidenceSince": material.get("processed_until", since)})
            self.writer.write_text(state_path, json.dumps(state, ensure_ascii=False, indent=2))
            # 轮次档案与待确认标记：主人确认后由 ApplyIteration 使用。
            report = self.build_report(round_id, results)
            rounds = self.home / "rounds"
            rounds.mkdir(parents=True, exist_ok=True)
            self.writer.write_text(rounds / (round_id + ".json"),
                                   json.dumps({"round": round_id, "created": time.time(),
                                               "report": report["text"], "results": results},
                                              ensure_ascii=False, indent=2))
            if report["changed"]:
                self.writer.write_text(self.home / "pending.json",
                                       json.dumps({"round": round_id, "created": time.time()},
                                                  ensure_ascii=False))
            if self.config.get("notifyQQ", True):
                try:
                    from tools.qq_notify import send_qq_text_message
                    receipt = send_qq_text_message("夜间维护：" + report["text"])
                    self.writer.write_text(run / "qqReceipt.json", json.dumps(receipt, ensure_ascii=False))
                except Exception as error:
                    self.writer.write_text(self.home / "notificationError.txt", type(error).__name__)
            return {"ok": all(row["state"] != "failed" for row in results),
                    "round": round_id, "report": report["text"], "results": results}
        finally:
            lock.release()
