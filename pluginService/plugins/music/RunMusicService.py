"""音乐插件依赖的安装与前台启动入口。

功能：保留酷狗 API 的安装、计划预览和启动能力。
实现：委托 MusicServiceInstaller，不在入口脚本重复 Git、npm 或进程逻辑。
注册参数：--plan 只查看清单；--install-only 安装后退出。
"""

import argparse
import json

from pluginService.plugins.music.MusicServiceInstaller import MusicServiceInstaller


def main():
    """无参数；解析命令行并执行音乐插件依赖的安装或启动。"""
    parser = argparse.ArgumentParser(description="SynLove 酷狗音乐依赖")
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--install-only", action="store_true")
    args = parser.parse_args()
    installer = MusicServiceInstaller()
    if args.plan:
        print(json.dumps(installer.config, ensure_ascii=False, indent=2))
        return 0
    try:
        target = installer.install()
        return 0 if args.install_only else installer.start(target)
    except (OSError, ValueError, RuntimeError) as error:
        print("音乐服务启动失败：" + str(error))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
