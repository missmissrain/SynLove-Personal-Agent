"""功能：复跑预演结果经真实 Core HTTP 和 Plugins MCP 入账的中断恢复。
注册参数：独立验收目录及可选技能草稿。只使用隔离任务，不连接设备和通道。
"""
import hashlib
import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path
from uuid import uuid4

import psutil
from coreService.CoreServiceHost import CoreServiceHost
from kernel.process.ProcessManager import ProcessManager
from kernel.registry.ServiceCatalog import ServiceCatalog
from pluginService.client.MemoryClient import MemoryClient
from pluginService.service.PluginService import PluginService
from rehearsal.RehearsalJournal import RehearsalJournal
from rehearsal.RehearsalPlanner import build_app_prompt


class RehearsalJournalAcceptance:
    """在可恢复的索引写入故障下核对正式预演记账入口。"""

    def run(self, root, draft=None):
        """root 为新目录，draft 为可选的待验证草稿；只写验收目录。"""
        root.mkdir()
        shutil.copytree("pluginService", root / "pluginService")
        delivery = "isolated-" + uuid4().hex
        seed = """
import { TaskStore } from './backend/packages/core/synlove-core/lib/types/agentTasks/TaskStore.js';
const [path,delivery] = process.argv.slice(1);
const store = new TaskStore(path);
const task = store.create_task('rehearsal', delivery, {delivery}, '独立界面预演验收', 'work');
store.update_task(task.id, {state:'succeeded', result:'观察到提交入口后已停止'});
store.db.close();
console.log(task.id);
"""
        cmd = ["node", "--disable-warning=ExperimentalWarning", "--input-type=module", "-e", seed,
               str(root / "runtime/agentTasks/taskStore.sqlite"), delivery]
        done = ProcessManager(Path.cwd()).run(cmd, timeout=20)
        if done.returncode:
            raise RuntimeError(done.stderr.decode("utf-8", "replace"))
        task_id = done.stdout.decode("utf-8").strip()
        cfg = root / "AcceptanceServices.json"
        entries = {"core":{"baseURL":"http://127.0.0.1:1/v1","management":"external"},
                   "plugins":{"baseURL":"http://127.0.0.1:1","management":"external",
                              "timelineDir":"timeline","graphDir":"graph","notebookDir":"notebook"}}
        cfg.write_text(json.dumps({"version":1,"services":entries}),encoding="utf8")
        os.environ["SYNLOVE_SERVICE_CONFIG"] = str(cfg.resolve())
        catalog = ServiceCatalog(cfg)
        core = CoreServiceHost("core", catalog, root)
        plugins = PluginService(root, port=0)
        workers = [threading.Thread(target=core.serve, args=("127.0.0.1",0), daemon=True),
                   threading.Thread(target=plugins.serve_forever, daemon=True)]
        for worker in workers:
            worker.start()
        try:
            deadline = time.monotonic() + 10
            while (not core.server or not plugins.server) and time.monotonic() < deadline:
                time.sleep(.02)
            entries["core"]["baseURL"] = f"http://127.0.0.1:{core.server.server_port}/v1"
            entries["plugins"]["baseURL"] = f"http://127.0.0.1:{plugins.server.server_port}"
            cfg.write_text(json.dumps({"version":1,"services":entries}),encoding="utf8")
            journal = RehearsalJournal(root,{})
            assert journal.find_task(delivery) == (task_id,"succeeded")
            started = time.time() - 2
            journal.save_state({"apps":{"本地流程夹具":{"device":"isolated-fixture","at":started,"delivery":delivery}}})
            skill = journal.skill_root / "rehearsal-app-fixture/SKILL.md"
            skill.parent.mkdir(parents=True)
            if draft is None:
                skill.write_text("# 合成技能示例\n\n看到提交入口即停止。\n", encoding="utf8")
            else:
                shutil.copyfile(draft, skill)
            index = root / "timeline/index.json"
            index.mkdir(parents=True)

            def record(label, invoke):
                """label 对应验收步骤，invoke 调用实际跨服务路径，返回请求回执。"""
                start, cpu = time.monotonic(), time.process_time()
                try:
                    value = invoke()
                    reply = {"ok":True,"value":value}
                except RuntimeError as error:
                    reply = {"ok":False,"error":str(error).replace(str(root),"<隔离目录>").replace(repr(str(root))[1:-1],"<隔离目录>")}
                print(json.dumps({"phase":label,"target":"Core HTTP / Plugins Memory MCP",
                    "input":{"delivery":delivery,"taskId":task_id},"receipt":reply,
                    "ms":round((time.monotonic()-start)*1000),
                    "cpuMs":round((time.process_time()-cpu)*1000),
                    "rssBytes":psutil.Process().memory_info().rss},ensure_ascii=False),flush=True)
                return reply

            prompt = build_app_prompt(root, {"forbidActions":["签到","发送","支付"],
                "devices":{"isolated-fixture":{"kind":"windows"}}},
                [{"name":"本地流程夹具","device":"isolated-fixture","flow":"观察提交入口"}])
            assert "android_shell" in prompt and "VPS" in prompt and "adb" not in prompt
            assert "签到、发送、支付" in prompt and "立即停手" in prompt
            printed_prompt = prompt.replace(str(root), "<隔离目录>")
            record("render-rehearsal-prompt", lambda: printed_prompt)
            failed = record("index-write-failed",journal.journal_pending)
            assert not failed["ok"]
            stamp = journal.state()["apps"]["本地流程夹具"]["journalPending"]["ts"]
            index.rmdir()
            time.sleep(.025)
            retry = record("retry-after-index-restored",RehearsalJournal(root,{}).journal_pending)
            assert retry["ok"]
            assert record("repeat-after-completion",RehearsalJournal(root,{}).journal_pending)["value"] == []
            date = time.strftime("%Y-%m-%d", time.localtime(stamp / 1000))
            mem = MemoryClient(root)
            rows = record("read-journal",lambda:mem.call("memory_read",{"date":date}))["value"]["entries"]
            search = record("normal-search",lambda:mem.call("self_memory_search",{"query":"本地流程夹具"}))
            assert "没有找到" in search["value"]["text"]
            assert len(rows) == 1 and rows[0]["role"] == "rehearsal"
            assert "rehearsal-app-fixture" in rows[0]["text"]
            assert journal.state()["apps"]["本地流程夹具"]["journaled"] == [delivery]
            print(json.dumps({"phase":"verified","skillSha256":hashlib.sha256(skill.read_bytes()).hexdigest()}),flush=True)
        finally:
            for host in (core,plugins):
                if host.server:
                    host.server.shutdown()
            for worker in workers:
                worker.join(5)


if __name__ == "__main__":
    RehearsalJournalAcceptance().run(*(Path(value).resolve() for value in sys.argv[1:]))
