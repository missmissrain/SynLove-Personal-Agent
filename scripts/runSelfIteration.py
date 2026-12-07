"""功能：既有 SynLove-SelfIteration 计划任务的主动服务启动入口。
实现：仅装配日志并进入唯一 ProactiveService，不另建自迭代 HTTP 服务或调度器。
注册参数：沿用 ProactiveService 的 root/host/port/interval 命令行参数。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from services.LogBus import bind, capture_stdio, install_excepthook  # noqa: E402
LOG = bind("iteration", ROOT)
capture_stdio("iteration", ROOT)
install_excepthook(LOG)
LOG.info("服务启动 runSelfIteration.py")

from proactive.ProactiveService import main as run_service  # noqa: E402


def main():
    """无参数；启动调度与 HTTP 服务。"""
    return run_service()


if __name__ == "__main__":
    main()
