"""自动化能力探测：自迭代、技能沉淀、主动探索与备份。

功能：只读现有运行状态文件与调度接口，确认每类自动化真的在跑且产物可复核，不新建任何状态。
注册参数：root 为仓库根，http 为 HttpProbe，settings 为配置。
默认参数：无。
"""

import io
import json
import os
import time

from verification.ProbeResult import ProbeResult
from kernel.registry.ServiceCatalog import ServiceCatalog


class AutomationProbe:
    """调度、技能、主动探索与备份。"""

    def __init__(self, root, http, settings):
        """root 为仓库根；http 为 HttpProbe；settings 预留。"""
        self.root = root
        self.http = http
        self.settings = settings

    def run(self):
        """无参数；返回自动化类 ProbeResult 列表。"""
        return [self._jobs(), self._pending_round(), self._skills(), self._proactive(), self._backup()]

    def _base(self):
        """无参数；读取主动行动服务基地址并去掉版本路径。"""
        base = str(ServiceCatalog(root=self.root).get_service("proactive").get("baseURL") or "").rstrip("/")
        return base[:-3] if base.endswith("/v1") else base

    def _jobs(self):
        """无参数；检查 8820 调度中的四类任务是否启用且无错误。"""
        status, data, error = self.http.get_json(self._base() + "/v1/status", timeout=12)
        jobs = ((data or {}).get("value") or {}).get("jobs") or []
        index = {job.get("name"): job for job in jobs}
        need = ("proactive", "fork-sync", "skills", "maintenance")
        missing = [name for name in need if name not in index]
        errored = [name for name in need if name in index and index[name].get("error")]
        ok = status == 200 and not missing and not errored
        detail = "任务=%d；缺失=%s；报错=%s" % (len(jobs), missing or "无", errored or "无")
        return ProbeResult("automation-jobs", "定时任务调度", ok, detail,
                           {"jobs": sorted(index)[:10]}, category="自动化")

    def _pending_round(self):
        """无参数；检查待确认轮次记录与补丁文件是否完整。"""
        home = os.path.join(self.root, "runtime", "nightlyMaintenance")
        pending_path = os.path.join(home, "pending.json")
        if not os.path.isfile(pending_path):
            return ProbeResult("automation-round", "自迭代待确认轮次", True, "当前没有待确认轮次",
                               skipped=True, category="自动化")
        try:
            pending = json.loads(io.open(pending_path, encoding="utf-8").read())
        except Exception as error:
            return ProbeResult("automation-round", "自迭代待确认轮次", False,
                               "pending.json 损坏：%s" % error, category="自动化")
        round_id = pending.get("round") or ""
        patch = os.path.join(home, round_id, "personalAgent", "changes.patch")
        record = os.path.join(home, "rounds", round_id + ".json")
        ok = bool(round_id) and os.path.isfile(patch) and os.path.getsize(patch) > 0 and os.path.isfile(record)
        detail = "轮次=%s；补丁=%s 字节；档案=%s" % (
            round_id, os.path.getsize(patch) if os.path.isfile(patch) else 0,
            "有" if os.path.isfile(record) else "无")
        return ProbeResult("automation-round", "自迭代待确认轮次", ok, detail,
                           {"round": round_id}, category="自动化")

    def _skills(self):
        """无参数；检查技能库数量与最近一次复盘结果。"""
        skills = os.path.join(self.root, "runtime", "dsh", "skills")
        count = len([name for name in os.listdir(skills)
                     if not name.startswith(".")]) if os.path.isdir(skills) else 0
        log = os.path.join(self.root, "runtime", "skill-review.log")
        last = ""
        if os.path.isfile(log):
            lines = [line for line in io.open(log, encoding="utf-8", errors="replace").read().splitlines() if "完成" in line]
            last = lines[-1] if lines else ""
        ok = count > 0 and bool(last)
        return ProbeResult("automation-skills", "技能沉淀", ok, "技能 %d 个；最近=%s" % (count, last[:120]),
                           {"count": count, "last": last[:200]}, category="自动化")

    def _proactive(self):
        """无参数；检查主动研究调度水位与卡片文件。"""
        base = os.path.join(self.root, "runtime", "dsh", "proactive")
        state_path = os.path.join(base, "state.json")
        cards_path = os.path.join(base, "cards.jsonl")
        state = {}
        if os.path.isfile(state_path):
            try:
                state = json.loads(io.open(state_path, encoding="utf-8").read())
            except Exception:
                state = {}
        cards = []
        if os.path.isfile(cards_path):
            for line in io.open(cards_path, encoding="utf-8", errors="replace").read().splitlines():
                if line.strip():
                    try:
                        cards.append(json.loads(line))
                    except Exception:
                        continue
        next_at = state.get("next_research_at")
        pending = [card for card in cards if card.get("status") == "pending"]
        ok = isinstance(next_at, (int, float)) and bool(cards)
        detail = "下次研究=%s；卡片 %d 张（待播 %d）" % (
            time.strftime("%m-%d %H:%M", time.localtime(next_at / 1000)) if isinstance(next_at, (int, float)) else "未排期",
            len(cards), len(pending))
        return ProbeResult("automation-proactive", "主动探索调度与卡片", ok, detail,
                           {"next_at": next_at, "cards": len(cards), "pending": len(pending)},
                           category="自动化")

    def _backup(self):
        """无参数；检查备份目录里的最新版本说明与压缩包。"""
        base = os.path.join(os.path.dirname(os.path.dirname(self.root)), "备份")
        if not os.path.isdir(base):
            return ProbeResult("automation-backup", "版本备份", False, "缺少备份目录：" + base,
                               category="自动化")
        zips = sorted([name for name in os.listdir(base) if name.lower().endswith(".zip")])
        docs = [name for name in os.listdir(base) if name.lower().endswith(".md")]
        ok = bool(zips) and bool(docs)
        latest = zips[-1] if zips else ""
        detail = "最新备份=%s；说明文档=%d 份" % (latest, len(docs))
        return ProbeResult("automation-backup", "版本备份", ok, detail,
                           {"zip": latest, "docs": docs[-2:]}, category="自动化")
