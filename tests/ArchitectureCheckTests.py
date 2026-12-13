"""功能：架构约束检查的测试——规则命中与允许目录放行。

注册参数：无；使用临时目录。
"""

import tempfile
import subprocess
import sys
import json
import unittest
from pathlib import Path

from tools.CheckArchitecture import ArchitectureCheck


class ArchitectureCheckTests(unittest.TestCase):
    """违规必须被发现，内核目录必须放行。"""

    def test_nested_tests_are_excluded_without_hiding_production_imports(self):
        """无参数；嵌套tests为测试层，兄弟生产源码及相似目录名仍必须命中。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ('businessRuntime/tests/Fixture.py', 'businessRuntime/Worker.py',
                         'businessRuntime/testsSupport/Worker.py'):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('import sqlite3\nimport subprocess\n', encoding='utf-8')
            self.assertEqual(ArchitectureCheck(root).violations(), [
                ('businessRuntime/Worker.py', 'sqlite3', ['kernel/storage']),
                ('businessRuntime/Worker.py', 'subprocess', ['kernel/process']),
                ('businessRuntime/testsSupport/Worker.py', 'sqlite3', ['kernel/storage']),
                ('businessRuntime/testsSupport/Worker.py', 'subprocess', ['kernel/process']),
            ])

    def test_terminal_runtime_source_is_checked_but_operational_data_is_skipped(self):
        """无参数；公共运行时源码须检查，运行数据目录仍不作为源码扫描。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("kernel/terminal/runtime/client/Bad.py", "runtime/Bad.py"):
                file = root / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text("import sqlite3\n", encoding="utf-8")
            self.assertEqual(ArchitectureCheck(root).violations(), [
                ("kernel/terminal/runtime/client/Bad.py", "sqlite3", ["kernel/storage"])])

    def test_detects_sqlite_outside_storage(self):
        """无参数；验证业务目录直接导入 sqlite3 被拒绝。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "plugins").mkdir()
            (root / "plugins" / "Bad.py").write_text("import sqlite3\n", encoding="utf-8")
            found = ArchitectureCheck(root).violations()
            self.assertEqual(found, [("plugins/Bad.py", "sqlite3", ["kernel/storage"])])

    def test_allows_kernel_storage(self):
        """无参数；验证自有存储基础层可以导入 sqlite3。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "kernel" / "storage").mkdir(parents=True)
            (root / "kernel" / "storage" / "Ok.py").write_text("import sqlite3\n", encoding="utf-8")
            self.assertEqual(ArchitectureCheck(root).violations(), [])

    def test_detects_subprocess_outside_process(self):
        """无参数；验证运维目录也不能绕过统一进程层。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools").mkdir()
            (root / "tools" / "Bad.py").write_text("import subprocess\n", encoding="utf-8")
            labels = [row[1] for row in ArchitectureCheck(root).violations()]
            self.assertIn("subprocess", labels)

    def test_import_forms_and_directory_boundary(self):
        """无参数；多项导入、别名和相似目录名均不能绕过规则。"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "kernel/storageFake"
            path.mkdir(parents=True)
            (path / "Bad.py").write_text(
                "import os, sqlite3 as db\nfrom requests import (\n get,\n)\n", encoding="utf-8")
            self.assertEqual([row[1] for row in ArchitectureCheck(tmp).violations()],
                             ["sqlite3", "requests"])

    def test_channel_imports_ignore_comments(self):
        """无参数；忽略注释，并允许通道使用自己凭据所需的公共原子存储。"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "channels"
            path.mkdir()
            file = path / "Channel.py"
            file.write_text('# kernel.storage\ntext = "import sqlite3"\n', encoding="utf-8")
            self.assertEqual(ArchitectureCheck(tmp).violations(), [])
            file.write_text("from kernel import storage as db\n", encoding="utf-8")
            self.assertEqual(ArchitectureCheck(tmp).violations(), [])

    def test_source_error_is_failure(self):
        """无参数；语法错误不能被漏扫并报告通过。"""
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "Bad.py").write_text("def broken(\n", encoding="utf-8")
            self.assertEqual(ArchitectureCheck(tmp).violations()[0][1], "source:SyntaxError")

    def test_core_task_storage_has_one_service_owner(self):
        """无参数；主动服务不得导入 Core 仓储，Core 本身和宿主装配允许访问。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for path in ('maintenance/Bad.py', 'coreService/Queries.py', 'coreService/CoreServiceHost.py'):
                file = root / path
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text('from coreService import storage\n', encoding='utf-8')
            self.assertEqual(ArchitectureCheck(root).violations(), [
                ('maintenance/Bad.py', 'cross-service->core.storage', ['services/CoreTaskClient'])])

    def test_cli_reports_success_failure_and_invalid_root(self):
        """无参数；验证实际脚本入口的输出和三种退出码。"""
        script = Path(__file__).resolve().parents[1] / "tools/CheckArchitecture.py"
        with tempfile.TemporaryDirectory() as tmp:
            for source, code in [("", 0), ("import sqlite3\n", 1)]:
                (Path(tmp) / "Example.py").write_text(source, encoding="utf-8")
                result = subprocess.run([sys.executable, "-X", "utf8", str(script), "--root", tmp],
                                        capture_output=True, text=True, encoding="utf-8")
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(json.loads(result.stdout)["count"], code)
            result = subprocess.run([sys.executable, "-X", "utf8", str(script), "--root", str(Path(tmp) / "missing")],
                                    capture_output=True)
            self.assertEqual(result.returncode, 2)

    def test_listening_control_can_only_be_assembled_by_proactive(self):
        """控制实现只允许主动服务导入；网关改用ProactiveClient，from别名不能绕过边界。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            sources = {'scripts/Gateway.py': 'from proactive import ListeningRouteService as local\n',
                       'proactive/Owner.py': 'from proactive.ListeningRouteService import ListeningRouteService\n',
                       'channels/Client.py': 'from proactive.ProactiveClient import ProactiveClient\n'}
            for name, source in sources.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(source, encoding='utf-8')
            self.assertEqual(ArchitectureCheck(root).violations(), [
                ('scripts/Gateway.py', 'cross-service->listening.control', ['proactive/ProactiveClient'])])

    def test_audio_decisions_and_preferences_are_owned_by_proactive(self):
        """通道禁止导入路由策略、偏好仓储或决策服务；仅HTTP客户端允许。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ('AudioRouteService', 'AudioRouteStore', 'AudioRoutePolicy'):
                file = root / 'channels' / (name + '.py')
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text('from proactive import ' + name + ' as local\n', encoding='utf-8')
            rows = ArchitectureCheck(root).violations()
            self.assertEqual(len(rows), 3)
            self.assertTrue(all(row[1] == 'cross-service->audio.decision' for row in rows))


if __name__ == "__main__":
    unittest.main()
