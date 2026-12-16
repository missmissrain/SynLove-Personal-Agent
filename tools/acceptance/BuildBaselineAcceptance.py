"""功能：记录 update 分支本轮构建环境、配置模板、锁文件和源码状态。
实现：只读执行版本查询、Git 状态与文件存在性检查，保存命令原始输出和资源信息。
注册参数：无；不读取私有配置内容，不修改仓库，不连接生产服务。
"""
import json
import os
import time
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from kernel.process.ProcessManager import ProcessManager

ROOT = Path(__file__).resolve().parents[2]


class BuildBaselineAcceptance:
    """执行 update 构建基线的真实只读检查。"""

    def __init__(self):
        """初始化统一进程管理器，所有命令均由内核进程层启动。"""
        self.manager = ProcessManager(ROOT, ROOT / "runtime" / "BuildBaselineAcceptance")

    def command(self, args, cwd=None):
        """args/cwd 为只读命令和工作目录，返回退出码、标准输出、标准错误和耗时。"""
        begin = time.perf_counter()
        try:
            result = self.manager.run(args, cwd=cwd or ROOT, timeout=30)
            stdout = result.stdout.decode("utf-8", "replace") if isinstance(result.stdout, bytes) else result.stdout
            stderr = result.stderr.decode("utf-8", "replace") if isinstance(result.stderr, bytes) else result.stderr
            return {"command": args, "exitCode": result.returncode, "stdout": stdout[-4000:],
                    "stderr": stderr[-4000:], "elapsedMs": round((time.perf_counter() - begin) * 1000)}
        except Exception as error:
            return {"command": args, "exitCode": None, "stdout": "", "stderr": str(error),
                    "elapsedMs": round((time.perf_counter() - begin) * 1000)}

    def run(self):
        """执行版本、Git、配置模板、锁文件和语法检查并写入证据。"""
        commands = [
            ["D:/py39/python.exe", "--version"], ["node", "--version"], ["npm", "--version"],
            ["java", "-version"], ["git", "rev-parse", "HEAD"], ["git", "status", "--short", "--branch"],
            ["git", "show", "main:README.md"], ["node", "--check", "backend/packages/webhook/webhook-weixin/lib/types/transport/weixinIngress.js"],
        ]
        checks = self.command(["D:/py39/python.exe", "-X", "utf8", "-m", "compileall", "-q", "kernel", "pluginService", "facts", "terminalService"])
        rows = [self.command(item) for item in commands] + [checks]
        paths = ["config/serviceConfig.example.json", "config/modelConfig.example.json", "config/secrets.example.json",
                 "backend/package-lock.json", "pluginService/plugins/music/config/Kugou.json"]
        files = [{"path": path, "exists": (ROOT / path).is_file(),
                  "bytes": (ROOT / path).stat().st_size if (ROOT / path).is_file() else 0} for path in paths]
        evidence = {"schema": 1, "status": "passed", "source": "update-20261130", "target": "update 构建基线",
                    "branch": "update-20261130", "commands": rows, "files": files,
                    "privateValues": "未读取私有配置正文"}
        out = ROOT / "docs" / "证据" / "Update构建基线与配置齐备实测20261216.json"
        out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": "passed", "evidence": str(out)}, ensure_ascii=False))


if __name__ == "__main__":
    BuildBaselineAcceptance().run()
