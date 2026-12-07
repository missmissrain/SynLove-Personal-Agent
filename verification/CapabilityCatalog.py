"""欣爱能力清单汇总。

功能：把各领域探测器组装成一次完整自检，供命令行入口调用；新增能力只需在这里登记一个探测器。
注册参数：root 为仓库根，deep 表示是否执行需要真实模型的深度用例。
默认参数：deep 为 False。
"""

from verification.HttpProbe import HttpProbe
from verification.Probes.AutomationProbe import AutomationProbe
from verification.Probes.GatewayProbe import GatewayProbe
from verification.Probes.MemoryProbe import MemoryProbe
from verification.Probes.PluginProbe import PluginProbe
from verification.Probes.ServiceHealthProbe import ServiceHealthProbe
from verification.Probes.TerminalProbe import TerminalProbe
from verification.Probes.VoiceProbe import VoiceProbe


class CapabilityCatalog:
    """能力探测注册表。"""

    def __init__(self, root, deep=False):
        """root 为仓库根；deep 控制是否跑需要真实模型或外部设备动作的用例。"""
        self.root = root
        self.deep = deep
        self.http = HttpProbe()
        self.settings = {}

    def probes(self):
        """无参数；按领域返回探测器实例列表。"""
        return [
            ServiceHealthProbe(self.root, self.http, self.settings),
            GatewayProbe(self.root, self.http, self.settings, deep=self.deep),
            MemoryProbe(self.root, self.http, self.settings),
            PluginProbe(self.root, self.http, self.settings),
            VoiceProbe(self.root, self.http, self.settings, deep=self.deep),
            TerminalProbe(self.root, self.http, self.settings),
            AutomationProbe(self.root, self.http, self.settings),
        ]

    def run(self):
        """无参数；逐个执行探测器并汇总结果（单个探测器异常不影响其它领域）。"""
        results = []
        for probe in self.probes():
            try:
                results.extend(probe.run())
            except Exception as error:  # noqa: BLE001
                from verification.ProbeResult import ProbeResult
                results.append(ProbeResult("probe-crash-" + probe.__class__.__name__,
                                           probe.__class__.__name__ + " 执行异常", False,
                                           "%s: %s" % (type(error).__name__, str(error)[:200]),
                                           category="基础设施"))
        return results
