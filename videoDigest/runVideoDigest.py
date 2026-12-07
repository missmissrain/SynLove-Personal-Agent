"""兼容旧视频命令行路径，使用统一业务 CLI，默认读取项目服务配置。"""
from pathlib import Path
import sys

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    from microServices.ServiceCli import ServiceCli
    sys.exit(ServiceCli("video", root).run(sys.argv[1:]))
