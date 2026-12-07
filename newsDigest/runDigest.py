"""旧新闻命令入口，保留批处理参数并转交服务；无独立运行配置。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if __name__ == "__main__":
    from microServices.ServiceCli import ServiceCli
    sys.exit(ServiceCli("digest", ROOT).run(sys.argv[1:]))
