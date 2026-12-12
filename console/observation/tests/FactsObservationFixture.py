"""功能：为控制台回归启动真实 Facts 和观测工作进程。
实现：临时项目根和回环端口，通过标准输入结束测试进程。
注册参数：命令行传入临时项目根目录。
"""
import os
import sys
from pathlib import Path
from threading import Thread
from time import monotonic, sleep

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT.parent / "backend-service")]

from facts.FactsService import FactsService
from facts.observation.ObservationRepository import ObservationRepository
from facts.observation.ObservationRuntime import ObservationRuntime


def main(root):
    """root 为临时项目根，向测试端发布随机端口并等待退出指令。"""
    events = root / "runtime" / "observation.db"
    observation = ObservationRuntime(root, events=events,
                                     modelhub=os.environ["SYNLOVE_TEST_MODELHUB_URL"])
    facts = FactsService(root, port=0, observation=observation,
                         observation_writer=ObservationRepository(events), observation_key="fixture-token")
    thread = Thread(target=facts.serve_forever, daemon=True)
    try:
        observation.start()
        thread.start()
        deadline = monotonic() + 4
        while facts.server is None and thread.is_alive() and monotonic() < deadline:
            sleep(0.01)
        if facts.server is None:
            raise RuntimeError("测试 Facts 服务启动失败")
        print(facts.server.server_port, flush=True)
        sys.stdin.read()
    finally:
        if facts.server is not None:
            facts.server.shutdown()
            facts.server.server_close()
        observation.close()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
