import json
import os
import sys
import time
import unittest
from pathlib import Path
root=Path(sys.argv[1]).resolve()
source=sys.argv[2] if len(sys.argv)>2 else 'working-tree'
os.chdir(root)
sys.path.insert(0,str(root))
sys.path.insert(0,str(root/'tests'))
patterns=['CoreTaskApiTests.py','PrimaryAgentStreamTests.py','HttpProbeTests.py','VoiceProbeTests.py','OfficialQqTransportTests.py','AsrSessionTests.py','RestartStackLifecycleTests.py','IterationSchedulerTests.py','IterationBranchTests.py','KernelTests.py','CodingPluginTests.py','NightlyMaintenanceTests.py','RefactorContractTests.py','TaskStoreRepositoryTests.py','SkillTranscriptTests.py','SkillQualityTests.py','SkillRepairTests.py','PluginLoaderTests.py','PluginServiceAppTests.py','MicroServiceTests.py','ServiceBoundaryTest.py','ArchitectureCheckTests.py','FactsDevicesTests.py','FactsChannelTests.py','MemoryWindowTests.py','HarnessServiceRpcTests.py','McpAdapterLifecycleTests.py','NotificationFactsTests.py','NotificationIngressTests.py','BrowserRuntimeTests.py','WebCollectionTests.py','NewsBrowserMcpTests.py','CrawlerPluginTests.py','PluginMcpTests.py','WeatherPluginTests.py','MusicPluginTests.py','NewsPluginTests.py','ReminderPluginTests.py','NewsScheduleClaimTests.py','MicroServiceStressTests.py','QqDeliveryTests.py','NotificationPullerTests.py','NotificationRelayTests.py','ServiceTlsTests.py']
patterns.append('CrawlerErrorTests.py')
patterns.extend(['VideoPluginTests.py', 'VideoDownloaderTests.py'])
patterns.extend(['VideoStepsTests.py', 'ReminderSettingsTests.py'])
patterns.extend(['PluginRuntimeTests.py', 'PluginReadinessTests.py'])
suite=unittest.TestSuite(unittest.defaultTestLoader.discover(str(root/'tests'),pattern=p) for p in patterns)
start=time.monotonic()
class RegressionResult(unittest.TextTestResult):
    """失败发生即打印用例名，避免长组合回归结束后才知道卡在哪条协议。"""

    def addError(self, test, error):
        """test/error为失败用例和异常信息；保留标准结果并立即输出简短定位。"""
        super().addError(test, error)
        print('\nERROR_NOW', test.id(), error[0].__name__, str(error[1]), flush=True)

    def addFailure(self, test, error):
        """test/error为断言失败；保留标准结果并立即输出用例名。"""
        super().addFailure(test, error)
        print('\nFAILURE_NOW', test.id(), str(error[1]), flush=True)

result=unittest.TextTestRunner(verbosity=1, resultclass=RegressionResult).run(suite)
report={'source':source,'python':sys.version,'patterns':patterns,'extraTests':0,'tests':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),'skipped':len(result.skipped),'seconds':round(time.monotonic()-start,2),'passed':result.wasSuccessful(),'problems':[{'test':str(t),'traceback':d} for t,d in result.failures+result.errors]}
path=root/'runtime/verification/BrowserRegression20261207.json'
path.parent.mkdir(parents=True,exist_ok=True)
path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({k:v for k,v in report.items() if k!='problems'},ensure_ascii=False))
raise SystemExit(not result.wasSuccessful())


