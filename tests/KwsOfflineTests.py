"""功能：验证唤醒词训练移出运行栈后的入口、资产路径和调用边界。
实现：临时目录、导入拦截与静态调用检查；不合成、训练或加载模型。注册参数：无。
"""
import ast
import hashlib
import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kernel.process.ProcessManager import ProcessManager
from tools.offline.kwsTraining.KwsConfig import KwsConfig

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "tools/offline/kwsTraining"


class KwsOfflineTests(unittest.TestCase):
    """源码移动不能改变资产目录、引入在线依赖或隐式加载模型。"""

    def test_help_is_available_without_training_dependencies(self):
        """无参数；直接运行新帮助入口，无需权重和训练依赖。"""
        with tempfile.TemporaryDirectory() as root:
            result = ProcessManager(root).run([sys.executable, "-X", "utf8",
                                               str(HOME / "RunTrain.py"), "--help"], timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        self.assertIn("--generate", result.stdout.decode("utf-8"))
        self.assertIn("--train", result.stdout.decode("utf-8"))

    def test_default_paths_preserve_previous_asset_locations(self):
        """无参数；迁移后项目根、数据、权重和TTS默认位置与原布局一致，不创建目录。"""
        keys = ("SYNLOVE_KWS_DATA", "SYNLOVE_KWS_MODEL", "SYNLOVE_KWS_TTS_DIR")
        env = {key: value for key, value in os.environ.items() if key not in keys}
        with patch.dict(os.environ, env, clear=True), patch.object(Path, "mkdir"):
            config = KwsConfig()
        self.assertEqual(config.root, ROOT)
        self.assertEqual(config.data_dir, ROOT / "runtime/kwsTraining/data")
        self.assertEqual(config.log_dir, ROOT / "runtime/kwsTraining")
        self.assertEqual(config.model_dir, ROOT.parents[1] / "SynLove-models/kws-cnn")
        self.assertEqual(config.tts_dir, ROOT.parents[1] / "SynLove-models/tts/vits-zh-aishell3")
        self.assertTrue(config.negative_sentences_file.is_file())

    def test_environment_overrides_and_prompt_content(self):
        """无参数；训练环境覆盖仍生效，文案文件移动前后字节一致。"""
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            env = {key: str(base / name) for key, name in (
                ("SYNLOVE_KWS_DATA", "data"), ("SYNLOVE_KWS_MODEL", "model"), ("SYNLOVE_KWS_TTS_DIR", "tts"))}
            with patch.dict(os.environ, env):
                config = KwsConfig(base)
            self.assertEqual(config.data_dir, base / "data")
            self.assertEqual(config.model_dir, base / "model")
            self.assertEqual(config.tts_dir, base / "tts")
        self.assertEqual(hashlib.sha256(config.negative_sentences_file.read_bytes()).hexdigest(),
                         "e9f8cc3793778ede9be19ed0616e20d2057daf51e774dfbc093b4731d226527f")

    def test_import_entry_does_not_import_models(self):
        """无参数；导入入口不能提前载入torch、sherpa或数据生成模块。"""
        original = __import__
        blocked = ("torch", "sherpa_onnx", "tools.offline.kwsTraining.Trainer",
                   "tools.offline.kwsTraining.TtsSynthesizer")
        def guard(name, *args, **kwargs):
            """name为模块名；拒绝隐藏的模型依赖加载。"""
            if any(name == item or name.startswith(item + ".") for item in blocked):
                raise AssertionError("入口提前加载：" + name)
            return original(name, *args, **kwargs)
        paths = list(sys.path)
        try:
            with patch("builtins.__import__", side_effect=guard):
                runpy.run_path(str(HOME / "RunTrain.py"), run_name="offline_import_probe")
        finally:
            sys.path[:] = paths

    def test_old_sources_removed_and_runtime_has_no_training_imports(self):
        """无参数；旧源码入口移除，运行Python代码不得反向导入离线训练工具。"""
        self.assertEqual(list((ROOT / "kwsTraining").glob("*.py")), [])
        violations = []
        for folder in ("backend", "channels", "facts", "services", "microServices", "scripts",
                       "pluginService", "maintenance", "iteration", "voice", "voiceRouting", "screenInitiative"):
            for path in (ROOT / folder).rglob("*.py"):
                if any(part in ("node_modules", "__pycache__", "vendor") for part in path.parts):
                    continue
                for node in ast.walk(ast.parse(path.read_text("utf-8-sig"))):
                    names = ([node.module or ""] if isinstance(node, ast.ImportFrom) else
                             [alias.name for alias in node.names] if isinstance(node, ast.Import) else [])
                    if any(name == "kwsTraining" or name.startswith(("kwsTraining.", "tools.offline.kwsTraining"))
                           for name in names):
                        violations.append(str(path.relative_to(ROOT)))
        self.assertEqual(violations, [])
