"""功能：兼容旧登录助手路径。注册参数沿用所属插件命令行参数。"""

import runpy
from pathlib import Path


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[4]
    runpy.run_path(str(root / "pluginService/plugins/music/tools/KugouLogin.py"), run_name="__main__")
