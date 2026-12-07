"""功能：用真实ffmpeg验证受管视频步骤的相对路径和失败语义；仅生成临时一秒视频。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

from kernel.process.ProcessManager import ProcessManager

ROOT = Path(__file__).resolve().parents[1]


class VideoStepsTests(unittest.TestCase):
    """进程迁移应保留调用工作目录，不把相对输入或输出再拼到输出目录下。"""

    def test_relative_paths_and_real_failed_input(self):
        """无参数；隔离子进程使用相对视频和输出目录，失败输入仍明确抛错且无有效产物。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            process = ProcessManager(root)
            made = process.run(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'lavfi',
                '-i', 'color=c=blue:s=160x120:d=1', '-f', 'lavfi', '-i',
                'sine=frequency=440:duration=1', '-shortest', '-c:v', 'mpeg4',
                '-c:a', 'aac', 'input.mp4'], timeout=20)
            self.assertEqual(made.returncode, 0, made.stderr)
            code = '''
from pathlib import Path
from pluginService.plugins.video.steps.AudioExtractor import AudioExtractor
from pluginService.plugins.video.steps.FrameSampler import FrameSampler
audio = AudioExtractor('audio').extract('input.mp4')
assert Path(audio).is_file()
frames = FrameSampler('frames', 160).sample('input.mp4', 2)
assert len(frames) == 2 and all(Path(path).is_file() for _, path in frames)
for step in (AudioExtractor('failed'), FrameSampler('failedFrames')):
    try:
        step.extract('missing.mp4') if hasattr(step, 'extract') else step.sample('missing.mp4')
    except RuntimeError as error:
        assert str(error)
    else:
        raise AssertionError('invalid video accepted')
'''
            env = {**os.environ, 'PYTHONUTF8': '1',
                   'PYTHONPATH': str(ROOT) + os.pathsep + os.environ.get('PYTHONPATH', '')}
            result = process.run([sys.executable, '-X', 'utf8', '-c', code], env=env, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((root / 'audio/input.asr.wav').is_file())
            self.assertEqual(len(list((root / 'frames').glob('frame-*.jpg'))), 2)
