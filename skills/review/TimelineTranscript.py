"""真实 skill 从时间线数据库取素材（与预演技能库分属两个领域）。

参数 root 为仓库根目录；since_ms/until_ms 为时间窗口；max_chars 为正文上限。

注册参数：
- daysDir：runtime/dsh/timeline/days。
- 只读 role=user / role=assistant，跳过 role=rehearsal，避免预演经验混进真实技能。
"""
import json
import os
import sqlite3
import time
from pathlib import Path


def timeline_transcript(root, since_ms, until_ms, max_chars=14000):
    """root为仓库根，since_ms/until_ms为毫秒窗口；返回与 transcriptBuilder 同形的字典，无素材返回 None。"""
    days = Path(root) / "runtime" / "dsh" / "timeline" / "days"
    if not days.is_dir():
        return None
    rows = []
    for path in sorted(days.glob("*.jsonl")):
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                item = json.loads(line)
            except Exception:
                continue
            role = str(item.get("role") or "")
            if role not in ("user", "assistant"):
                continue
            ts = int(item.get("ts") or 0)
            if ts < since_ms or ts >= until_ms:
                continue
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            rows.append((ts, role, text))
    rows.extend(_task_rows(root, since_ms, until_ms))
    if not rows:
        return None
    rows.sort(key=lambda item: item[0])
    # 从窗口尾部往前取，保证不超字符预算，再按时间正序渲染。
    picked = []
    total = 0
    for ts, role, text in reversed(rows):
        if total + len(text) > max_chars and picked:
            break
        picked.append((ts, role, text))
        total += len(text)
    picked.reverse()
    lines = []
    for ts, role, text in picked:
        stamp = time.strftime("%m-%d %H:%M", time.localtime(ts / 1000))
        label = {"user": "用户", "assistant": "我", "task": "任务"}.get(role, role)
        lines.append("[%s %s] %s" % (stamp, label, text))
    # 任务回执本身就是可复核的素材；没有用户对话时也要让复盘继续，否则真实任务永远进不了沉淀。
    task_texts = [text for _, role, text in picked if role == "task" and len(text) >= 16]
    return {"text": "\n".join(lines),
            "evidence": task_texts[-3:],
            "start_ts": picked[0][0],
            "end_ts": picked[-1][0],
            "turns": len([item for item in picked if item[1] == "user"]),
            "truncated": len(picked) < len(rows),
            "processed_until": picked[-1][0] + 1}


def _task_rows(root, since_ms, until_ms):
    """root为仓库根；把窗口内后台任务的目标、结果与最近步骤并入复盘素材。"""
    path = Path(root) / "runtime" / "agentTasks" / "taskStore.sqlite"
    if not path.is_file():
        return []
    out = []
    try:
        con = sqlite3.connect("file:%s?mode=ro" % path.as_posix(), uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "select id,request,result,error,notice,updated,progress from agentTasks "
            "where updated>=? and updated<? order by updated", (since_ms, until_ms)).fetchall()
        con.close()
    except Exception:
        return []
    for row in rows:
        stamp = int(row["updated"] or 0)
        head = str(row["request"] or "").strip().replace("\n", " ")[:240]
        result = str(row["result"] or row["notice"] or row["error"] or "").strip()
        result = result.replace("\n", " ")[:700]
        lines = ["目标：" + head]
        if result and result != "None":
            lines.append("结果：" + result)
        progress = str(row["progress"] or "").strip()
        if progress and progress != "None":
            steps = [item.strip() for item in progress.splitlines() if item.strip()][-3:]
            if steps:
                lines.append("步骤：" + " / ".join(item[:200] for item in steps))
        out.append((stamp, "task", "\n".join(lines)))
    return out
