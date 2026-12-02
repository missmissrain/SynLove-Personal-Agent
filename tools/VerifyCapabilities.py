"""能力自检命令行入口。

功能：跑一遍欣爱全能力自检，打印中文表格并写出 JSON/中文 Markdown 报告；不修改任何运行状态。
注册参数：--deep 启用需要真实模型回复的用例；--only 只跑某个领域；--out 指定报告目录。
默认参数：deep=False，only 为空（全部），out=runtime/verification。
"""

import argparse
import io
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from verification.CapabilityCatalog import CapabilityCatalog  # noqa: E402
from kernel.process.ProcessManager import ProcessManager  # noqa: E402


_PROCESS_MANAGER = ProcessManager(ROOT)


def read_git_head():
    """无传入参数；执行 git rev-parse --short HEAD 返回仓库提交号，任何失败都返回空字符串。"""
    try:
        done = _PROCESS_MANAGER.run(["git", "rev-parse", "--short", "HEAD"],
                                    cwd=ROOT, timeout=10)
    except (OSError, ValueError):
        return ""
    if done.returncode != 0:
        return ""
    return done.stdout.decode("utf-8", "replace").strip()


def render_table(results):
    """results 为 ProbeResult 列表；返回中文对齐表格文本。"""
    lines = ["| 领域 | 能力 | 结果 | 说明 |", "| --- | --- | --- | --- |"]
    for item in results:
        lines.append("| %s | %s | %s | %s |" % (item.category, item.title, item.status(),
                                                item.detail.replace("|", "/")[:160]))
    return "\n".join(lines)


def main(argv=None):
    """argv 为命令行参数；无返回值，异常以退出码体现。"""
    parser = argparse.ArgumentParser(description="欣爱能力自检")
    parser.add_argument("--deep", action="store_true", help="包含需要真实模型回复的用例")
    parser.add_argument("--only", default="", help="只跑指定领域的用例（按类别名过滤）")
    parser.add_argument("--out", default=os.path.join(ROOT, "runtime", "verification"),
                        help="报告输出目录")
    args = parser.parse_args(argv)

    started = time.time()
    results = CapabilityCatalog(ROOT, deep=args.deep).run()
    if args.only:
        results = [item for item in results if args.only in item.category or args.only in item.case_id]

    passed = [item for item in results if item.ok and not item.skipped]
    failed = [item for item in results if not item.ok and not item.skipped]
    skipped = [item for item in results if item.skipped]

    os.makedirs(args.out, exist_ok=True)
    git_head = read_git_head()
    payload = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "deep": args.deep,
               "git_head": git_head,
               "seconds": round(time.time() - started, 1),
               "total": len(results), "passed": len(passed), "failed": len(failed),
               "skipped": len(skipped), "results": [item.to_dict() for item in results]}
    json_path = os.path.join(args.out, "latest.json")
    io.open(json_path, "w", encoding="utf-8", newline="\n").write(
        json.dumps(payload, ensure_ascii=False, indent=2))

    md = ["# 欣爱能力自检报告", "",
          "提交：%s" % (git_head or "未知"),
          "时间：%s　模式：%s　耗时：%.1fs" % (payload["at"], "深度" if args.deep else "标准", payload["seconds"]),
          "总计 %d 项：通过 %d，失败 %d，跳过 %d" % (len(results), len(passed), len(failed), len(skipped)),
          "", render_table(results), ""]
    if failed:
        md.append("## 失败清单")
        md.append("")
        for item in failed:
            md.append("- **%s**（%s）：%s" % (item.title, item.case_id, item.detail[:300]))
        md.append("")
    md_path = os.path.join(args.out, "latest.md")
    io.open(md_path, "w", encoding="utf-8", newline="\n").write("\n".join(md))

    print(render_table(results))
    print("")
    print("总计 %d：通过 %d，失败 %d，跳过 %d（%.1fs）" % (
        len(results), len(passed), len(failed), len(skipped), payload["seconds"]))
    print("报告：%s" % md_path)
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
