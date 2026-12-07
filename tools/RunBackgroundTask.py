"""功能：既有Windows计划任务向统一主动服务提交技能复盘或夜间维护。

实现：只提交登记任务，不再直接runpy执行业务；参数task只允许skills或maintenance。
"""
import argparse
import json
from contextlib import redirect_stdout, redirect_stderr
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from proactive.ProactiveClient import ProactiveClient


def main(argv=None, root=None, client=None):
    """argv选择固定任务，root/client可注入测试；只记录服务接收结果，不声明业务已完成。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--task", choices=("skills", "maintenance"), required=True)
    args = parser.parse_args(argv)
    root = Path(root or ROOT)
    file = root / "runtime" / (args.task + "-scheduled.log")
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("a", encoding="utf-8", buffering=1) as output, redirect_stdout(output), redirect_stderr(output):
        try:
            value = (client or ProactiveClient(root)).run_job(args.task)
            print(json.dumps({"ok": True, "accepted": True, "task": args.task, "value": value}, ensure_ascii=False))
            return 0
        except Exception as error:
            print(json.dumps({"ok": False, "errorType": type(error).__name__, "error": str(error)[:240]}, ensure_ascii=False))
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
