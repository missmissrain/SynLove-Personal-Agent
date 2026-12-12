"""自动化能力探测：自迭代、技能沉淀、主动探索与备份。

功能：只通过主动行动服务状态接口确认调度、维护、技能与观察状态；备份目录只读核查。
注册参数：root 为仓库根，http 为 HttpProbe，settings 为配置。
默认参数：无。
"""

from verification.ProbeResult import ProbeResult
from verification.ProbeRunner import ProbeRunner
from kernel.registry.ServiceCatalog import ServiceCatalog


class AutomationProbe:
    """调度、技能、主动探索与备份。"""

    def __init__(self, root, http, settings):
        """root 为仓库根；http 为 HttpProbe；settings 预留。"""
        self.root = root
        self.http = http
        self.settings = settings

    def run(self, only=""):
        """only 为可选领域或案例筛选；只执行命中的回调。"""
        return ProbeRunner.run([
            ('automation-jobs', '自动化', self._jobs),
            ('automation-round', '自动化', self._pending_round),
            ('automation-skills', '自动化', self._skills),
            ('automation-proactive', '自动化', self._proactive),
            ('automation-backup', '自动化', self._backup)
        ], only)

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
        """无参数；从主动服务获取待确认轮次及补丁档案的所属状态。"""
        status, data, error = self.http.get_json(self._base() + "/v1/maintenance/round", timeout=12)
        value = ((data or {}).get("value") or {}) if isinstance(data, dict) else {}
        if status != 200 or not isinstance(value.get("pending"), bool):
            return ProbeResult("automation-round", "自迭代待确认轮次", False,
                               "主动服务轮次查询失败：%s" % (error or status), category="自动化")
        if not value["pending"]:
            return ProbeResult("automation-round", "自迭代待确认轮次", True, "当前没有待确认轮次",
                               skipped=True, category="自动化")
        if value.get("errorType"):
            return ProbeResult("automation-round", "自迭代待确认轮次", False,
                               "维护轮次记录异常：%s" % value["errorType"], category="自动化")
        round_id = value.get("round") or ""
        size = value.get("patchBytes") or 0
        ok = bool(round_id) and size > 0 and value.get("recordExists") is True
        detail = "轮次=%s；补丁=%s 字节；档案=%s" % (
            round_id, size, "有" if value.get("recordExists") else "无")
        return ProbeResult("automation-round", "自迭代待确认轮次", ok, detail,
                           {"round": round_id}, category="自动化")

    def _skills(self):
        """无参数；经主动服务技能活动快照检查技能数量和最近复盘。"""
        status, data, error = self.http.get_json(self._base() + "/v1/status", timeout=12)
        value = ((data or {}).get("value") or {}) if isinstance(data, dict) else {}
        rows = value.get("activities") if isinstance(value.get("activities"), list) else []
        count = sum(1 for row in rows if isinstance(row, dict)
                    and str(row.get("id", "")).startswith("skill-") and row.get("id") != "skill-review")
        last = next((row.get("text", "") for row in rows if isinstance(row, dict)
                     and row.get("id") == "skill-review"), "")
        if status != 200:
            return ProbeResult("automation-skills", "技能沉淀", False,
                               "主动服务技能查询失败：%s" % (error or status), category="自动化")
        ok = count > 0 and bool(last)
        return ProbeResult("automation-skills", "技能沉淀", ok, "技能 %d 个；最近=%s" % (count, last[:120]),
                           {"count": count, "last": last[:200]}, category="自动化")

    def _proactive(self):
        """无参数；从主动服务读取研究调度水位与卡片状态。"""
        status, data, error = self.http.get_json(self._base() + "/v1/research/status", timeout=12)
        value = ((data or {}).get("value") or {}) if isinstance(data, dict) else {}
        next_at = value.get("nextAt")
        count = value.get("cards", 0)
        pending = value.get("pending", 0)
        ok = status == 200 and not value.get("errorType") and isinstance(next_at, (int, float)) and count > 0
        detail = "下次研究=%s；卡片 %s 张（待播 %s）" % (next_at or "未排期", count, pending)
        if status != 200:
            detail = "主动服务研究查询失败：%s" % (error or status)
        elif value.get("errorType"):
            detail = "主动研究状态异常：%s" % value["errorType"]
        return ProbeResult("automation-proactive", "主动探索调度与卡片", ok, detail,
                           {"next_at": next_at, "cards": count, "pending": pending},
                           category="自动化")

    def _backup(self):
        """无参数；从主动服务读取维护备份的可核查摘要。"""
        status, data, error = self.http.get_json(self._base() + "/v1/maintenance/backups", timeout=12)
        value = ((data or {}).get("value") or {}) if isinstance(data, dict) else {}
        ok = status == 200 and value.get("available") is True
        latest = value.get("latest") or ""
        docs = value.get("docs") if isinstance(value.get("docs"), list) else []
        detail = "最新备份=%s；说明文档=%d 份" % (latest, len(docs)) if status == 200 else \
                 "主动服务备份查询失败：%s" % (error or status)
        return ProbeResult("automation-backup", "版本备份", ok, detail,
                           {"zip": latest, "docs": docs}, category="自动化")
