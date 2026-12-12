"""夜间维护回归测试：使用临时源码与假CLI，不调用模型；验证并发覆盖、越界及失败隔离。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from maintenance.RepositoryWorkspace import RepositoryWorkspace
from maintenance.NightlyMaintenance import NightlyMaintenance


class NightlyMaintenanceTests(unittest.TestCase):
    """验证自动维护的真实补丁生成与应用边界。"""

    def test_core_session_failure_does_not_consume_maintenance_day(self):
        """无参数；Core 会话查询失败时不写已运行日期，保留重试机会。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo = root / "repository"
            repo.mkdir()
            config = root / "settings.json"
            config.write_text(json.dumps({"repositories": [{"name": "fixture", "path": str(repo),
                "checks": [["python", "-V"]]}]}), encoding="utf-8")
            service = NightlyMaintenance(root, config)
            with patch.object(service, "busy_state", return_value=False), patch(
                    "services.CoreSessionClient.CoreSessionClient.transcript",
                    side_effect=RuntimeError("Core unavailable")):
                with self.assertRaisesRegex(RuntimeError, "Core unavailable"):
                    service.run_once()
            self.assertFalse((service.home / "state.json").exists())

    def make_workspace(self, root):
        """root为临时目录，创建带私有配置及嵌套配置模块的源码。"""
        source = root / "production"
        source.mkdir()
        (source / "example.py").write_text("value = 1\n", encoding="utf-8")
        (source / "config").mkdir()
        (source / "config/private.json").write_text('{"key":"private"}', encoding="utf-8")
        (source / "skills/config").mkdir(parents=True)
        (source / "skills/config/Loader.py").write_text("value = 2\n", encoding="utf-8")
        box = RepositoryWorkspace(source, root / "isolated")
        box.prepare_workspace()
        return box

    def test_process_timeout_cleans_up_descendant(self):
        """无参数；真实启动父子进程，超时后确认整棵任务树退出且日志保留。"""
        from tools.ProcessProbe import ProcessProbe
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / 'Settings.json'
            config.write_text('{}', encoding='utf-8')
            service = NightlyMaintenance(root, config)
            pid_file = root / 'child.pid'
            log = root / 'check.log'
            script = (
                'import subprocess,sys,time;from pathlib import Path;'
                'child=subprocess.Popen([sys.executable,"-c","import time;time.sleep(30)"]);'
                'Path(sys.argv[1]).write_text(str(child.pid));'
                'print("child-ready",flush=True);time.sleep(30)')
            try:
                with self.assertRaisesRegex(RuntimeError, '维护任务超时'):
                    service.run_process([sys.executable, '-X', 'utf8', '-c', script, str(pid_file)],
                                        root, 2, log)
                self.assertTrue(pid_file.is_file())
                self.assertFalse(ProcessProbe.process_alive(int(pid_file.read_text())))
                self.assertIn('child-ready', log.read_text(encoding='utf-8'))
            finally:
                service.process.stop_all()

    def test_patch_preserves_user_git_and_secrets(self):
        """真实Git补丁应用成功，私有配置不进入隔离区，嵌套源码配置模块仍保留。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            box = self.make_workspace(root)
            self.assertFalse((box.work / "config").exists())
            self.assertTrue((box.work / "skills/config/Loader.py").exists())
            (box.work / "example.py").write_text("value = 3\n", encoding="utf-8")
            patch_file = root / "result.patch"
            names = box.collect_patch(patch_file)
            box.apply_patch(patch_file, names)
            self.assertEqual((box.source / "example.py").read_text(), "value = 3\n")
            self.assertFalse((box.source / ".git").exists())

    def test_concurrent_user_edit_is_preserved(self):
        """隔离区完成后人工又修改原文件，自动维护必须拒绝应用。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            box = self.make_workspace(root)
            (box.work / "example.py").write_text("value = 3\n", encoding="utf-8")
            patch_file = root / "result.patch"
            names = box.collect_patch(patch_file)
            (box.source / "example.py").write_text("value = 5\n", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                box.apply_patch(patch_file, names)
            self.assertEqual((box.source / "example.py").read_text(), "value = 5\n")

    def test_delete_and_secret_changes_rejected(self):
        """删除文件和写入凭据都不能作为自动补丁应用。"""
        with tempfile.TemporaryDirectory() as temp:
            box = self.make_workspace(Path(temp))
            (box.work / "example.py").unlink()
            with self.assertRaises(RuntimeError):
                box.collect_patch(Path(temp) / "bad.patch")
            self.assertFalse(box.allowed_path("../outside.py"))
            self.assertFalse(box.allowed_path("config/model.json"))
            self.assertFalse(box.allowed_path("privateKeys/key.pem"))

    def test_failed_check_never_changes_production(self):
        """假Codex写出补丁但验收失败时，生产代码保持原样。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            box = self.make_workspace(root)
            source = box.source
            (root / "prompts").mkdir()
            (root / "prompts/NightlyMaintenance.md").write_text("test", encoding="utf-8")
            config = root / "settings.json"
            config.write_text(json.dumps({}), encoding="utf-8")
            service = NightlyMaintenance(root, config)
            def fake_process(args, cwd, timeout, log):
                """假执行器模拟模型成功、验收失败。"""
                return 1
            def fake_codex(settings, prompt, work, timeout, purpose):
                """settings/prompt/work/timeout/purpose 为编码请求；模拟隔离设备写文件。"""
                self.assertEqual(purpose, "nightlyMaintenance")
                (work / "example.py").write_text("value = 3\n", encoding="utf-8")
                return {"text": "fixture", "patch": b"", "device": "fixture", "jobId": "fixture"}
            with patch.object(service, "fork_repo", return_value=box.work), \
                    patch.object(service, "run_process", side_effect=fake_process) as checks, patch(
                    "pluginService.client.CodingTaskClient.CodingTaskClient") as dispatcher:
                dispatcher.return_value.execute_task.side_effect = fake_codex
                with self.assertRaisesRegex(RuntimeError, "未通过验收"):
                    service.run_repository({"name": "example", "path": str(source),
                                            "autoApply": True, "checks": [["check"]]},
                                           root / "run", "fakeCodex", "fixture-round")
                checks.assert_called_once()
                dispatcher.return_value.execute_task.assert_called_once()
            self.assertEqual((source / "example.py").read_text(), "value = 1\n")
