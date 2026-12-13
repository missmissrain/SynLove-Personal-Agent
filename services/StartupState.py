"""功能：启动器通过Facts记录暂停事实版本，保留启动期间的新停止意图。
实现：只读取公开HTTP，运行阶段日志归启动器；不打开Facts私有暂停文件。
注册参数：root为工程根；client可注入隔离Facts接口。
"""

import json
import time
from pathlib import Path
from facts.FactsClient import FactsClient


class StartupState:
    """使用标记快照避免新收到的停机指令被旧启动流程清除。"""

    def __init__(self, root, client=None):
        """root为工程目录；client为Facts接口，记录启动前版本与单调时钟起点。"""
        self.root = Path(root)
        self.client = client or FactsClient(root=self.root)
        self.before = self.client.startup_state("snapshot")["revision"]
        self.started = time.monotonic()

    def was_stopped(self):
        """无参数；启动中产生不同停止标记则取消本次启动。"""
        return self.client.startup_state("check", self.before)["stopped"]

    def complete_start(self):
        """无参数；只消费启动前的旧暂停，不删除新停机标记。"""
        return self.client.startup_state("complete", self.before)["completed"]

    def record_stage(self, stage):
        """stage为不含敏感值的阶段名；追加耗时证据，不写模型配置或凭据。"""
        target = self.root / "runtime" / "startup-events.jsonl"
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as output:
            output.write(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"),
                                     "stage": stage, "elapsedSeconds": round(time.monotonic() - self.started, 3)},
                                    ensure_ascii=False) + "\n")
