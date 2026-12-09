"""入站审计：回答「过去 N 小时到底收到几条、处理成几条、哪几条没成」。

从 Facts 获取入站汇总、失败原因及可选断连证据，输出文本或 JSON。

注册参数（命令行）：
    --hours 24      统计最近多少小时
    --json          输出 JSON 而不是表格
    --probe         额外扫探针日志里的断连/停摆窗口
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from facts.FactsClient import FactsClient

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

def print_report(summary: dict, gaps: list[str]) -> None:
    """打印人读报告。参数 summary：delivery_summary 的结果；gaps：probe_gaps 的结果。"""
    print(f'=== 入站审计（最近 {summary["window_hours"]} 小时）===')
    print(f'  收到消息：{summary["total"]} 条')
    for status, count in summary["status"].items():
        label = {"injected": "已交给模型", "failed_terminal": "失败（终态）"}.get(status, status)
        print(f'    {label}：{count} 条')
    if summary["oldest"]:
        print(f'  时间范围：{summary["oldest"]} ~ {summary["newest"]}')

    print("")
    if summary["failures"]:
        print(f'=== 没处理成的 {len(summary["failures"])} 条 ===')
        for item in summary["failures"]:
            when = datetime.fromtimestamp(item["received_at"] / 1000).strftime("%m-%d %H:%M:%S")
            print(f'  {when}  {item["reason"][:120]}')
    else:
        print("=== 没有失败记录 ===")

    print("")
    print("=== 链路中断证据 ===")
    if gaps:
        for line in gaps:
            print("  " + line)
    else:
        print("  现有探针窗口内未发现中断记录")



def main(argv: list[str] | None = None) -> int:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="入站审计：收到几条、成没成、有没有断过")
    parser.add_argument("--hours", type=float, default=24, help="统计最近多少小时")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--probe", action="store_true", help="额外扫探针日志找断连窗口")
    args = parser.parse_args(argv)

    try:
        audit = FactsClient(root=ROOT).inbound_audit(args.hours, args.probe)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"入站审计失败：{error}", file=sys.stderr)
        return 1
    summary, gaps = audit["summary"], audit["gaps"]
    summary["window_hours"] = args.hours
    for field in ("oldest", "newest"):
        if summary[field] is not None:
            summary[field] = datetime.fromtimestamp(summary[field] / 1000).strftime("%Y-%m-%d %H:%M:%S")
    if args.json:
        print(json.dumps({"summary": summary, "gaps": gaps}, ensure_ascii=False, indent=2))
    else:
        print_report(summary, gaps)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
