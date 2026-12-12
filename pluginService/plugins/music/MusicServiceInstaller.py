"""酷狗音乐 API 安装器。

功能：按固定版本安装并前台运行音乐插件依赖的 Node API。
实现：通过共享 ProcessManager 执行 Git、npm 和 Node，不重复模型安装逻辑。
注册参数：root 为项目根，默认从本文件定位；清单为插件目录 config/MusicInstall.json。
"""

import json
import os
import shutil
from pathlib import Path

from kernel.process.ProcessManager import ProcessManager
from kernel.transport.HttpJson import split_url


class MusicServiceInstaller:
    """音乐插件依赖安装与启动的唯一入口。"""

    def __init__(self, root=None):
        """root 为项目根；读取音乐插件专属安装清单。"""
        self.root = Path(root or Path(__file__).resolve().parents[3]).resolve()
        path = self.root / "pluginService/plugins/music/config/MusicInstall.json"
        self.config = json.loads(path.read_text(encoding="utf-8-sig"))
        self.settings = json.loads(path.with_name("Kugou.json").read_text(encoding="utf-8-sig"))
        self.process = ProcessManager(self.root)

    def run_command(self, args, cwd):
        """args 为命令数组，cwd 为运行目录；非零退出显式报错。"""
        done = self.process.run(args, cwd=cwd,
                                shell=os.name == "nt" and str(args[0]).lower().endswith(".cmd"))
        if done.returncode:
            raise RuntimeError("音乐依赖命令失败，退出码 " + str(done.returncode))
        return done

    def install(self):
        """无参数；安装清单指定的 Git 版本与 npm 运行依赖。"""
        cfg = self.config
        target = (self.root / self.settings["apiDir"]).resolve()
        if not target.is_relative_to(self.root):
            raise ValueError("音乐依赖安装路径越界")
        if not (target / ".git").is_dir():
            if target.exists() and any(target.iterdir()):
                raise RuntimeError("音乐依赖目录非空，未覆盖：" + str(target))
            target.parent.mkdir(parents=True, exist_ok=True)
            self.run_command(["git", "clone", "--no-checkout", cfg["repo"], str(target)], self.root)
            self.run_command(["git", "checkout", "--detach", cfg["ref"]], target)
        actual = self.run_command(["git", "rev-parse", "HEAD"], target).stdout.decode("utf-8", "replace").strip()
        if actual != cfg["ref"]:
            raise RuntimeError("音乐依赖版本与安装清单不一致")
        npm = shutil.which("npm")
        if not npm:
            raise RuntimeError("音乐服务需要 npm")
        self.run_command([npm, "install", "--omit=dev", "--no-audit", "--no-fund"], target)
        return target

    def start(self, target):
        """target 为已安装的 API 目录；按唯一运行配置的回环地址在前台启动 Node。"""
        node = shutil.which("node")
        if not node:
            raise RuntimeError("音乐服务需要 Node.js")
        address = split_url(self.settings["apiBase"])
        if (address.scheme != "http" or address.hostname not in ("127.0.0.1", "localhost", "::1")
                or not address.port or address.username or address.password
                or address.query or address.fragment or address.path not in ("", "/")):
            raise ValueError("音乐 API 本机启动需要显式配置 HTTP 回环地址与端口")
        env = {**os.environ, "PORT": str(address.port), "HOST": address.hostname}
        done = self.process.run([node, "app.js"], cwd=target, env=env, timeout=86400)
        return done.returncode
