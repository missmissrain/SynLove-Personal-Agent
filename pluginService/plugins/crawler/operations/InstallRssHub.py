"""功能：安装抓取插件现有的本机 RSSHub。默认上游分支 master，已有构建可用 --force 重建。"""

import argparse
import shutil
from pathlib import Path

from kernel.process.ProcessManager import ProcessManager
from pluginService.plugins.crawler.operations.RssHubRuntime import RssHubRuntime


class InstallRssHub:
    """使用统一进程管理执行 Git 与构建命令。"""

    def __init__(self, root):
        """root 为项目根；安装位置沿用现有 RSSHub 检出。"""
        self.root = root
        self.folder = RssHubRuntime(root).directory()
        self.manager = ProcessManager(root)

    def run(self, command, cwd):
        """command 为原生命令参数，cwd 为工作目录；失败显示退出码及日志尾部。"""
        print("+", command[0], command[1], flush=True)
        result = self.manager.run(command, cwd=cwd, timeout=1800)
        if result.returncode:
            tail = (result.stderr or result.stdout or b"").decode("utf-8", "replace")[-1000:]
            raise RuntimeError(f"RSSHub 命令失败（{result.returncode}）：{tail}")

    def install(self, repo, ref, force=False):
        """repo/ref 为 Git 仓库和版本；force 控制是否重建已有构建。"""
        pnpm = shutil.which("pnpm")
        if not shutil.which("node") or not pnpm:
            raise RuntimeError("请先安装 Node 20+ 与 pnpm")
        if (self.folder / "package.json").is_file():
            self.run(["git", "fetch", "--depth", "1", "origin", ref], self.folder)
            self.run(["git", "checkout", "FETCH_HEAD"], self.folder)
        else:
            self.folder.parent.mkdir(parents=True, exist_ok=True)
            self.run(["git", "clone", "--depth", "1", "--branch", ref, "--", repo, str(self.folder)], self.root)
        entry = self.folder / "dist/index.mjs"
        if force or not entry.is_file():
            for step in ("install", "build"):
                self.run([pnpm, step], self.folder)
        if not entry.is_file():
            raise RuntimeError("RSSHub 构建未生成 dist/index.mjs")
        return entry


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="安装本机 RSSHub")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--repo", default="https://github.com/DIYgod/RSSHub.git")
    parser.add_argument("--ref", default="master")
    args = parser.parse_args()
    print("完成：", InstallRssHub(Path(__file__).resolve().parents[4]).install(args.repo, args.ref, args.force))
