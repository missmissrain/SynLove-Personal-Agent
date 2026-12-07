"""功能：验证唯一视频下载器的路径、Cookie归属、时长与错误；使用假下载器，不访问网站。"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from pluginService.plugins.video.steps.LoginRequired import LoginRequired
from pluginService.plugins.video.steps.videoDownloader import videoDownloader


class VideoDownloaderTests(unittest.TestCase):
    """下载留在受管Worker内；不启动8088或用户浏览器，不读取规范源码的Cookie。"""

    def test_local_upload_does_not_load_downloader_or_network(self):
        """无参数；已上传文件直接返回，网络和外部下载依赖均不触发。"""
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'input.mp4'
            file.write_bytes(b'fixture')
            with patch('kernel.transport.HttpText.HttpText.validate_url') as network:
                self.assertEqual(videoDownloader({}, folder).fetch(str(file)), str(file.resolve()))
            network.assert_not_called()

    def test_cookie_root_limits_and_public_video(self):
        """无参数；Cookie取绑定数据根，时长上限有效，缺Cookie的公开视频仍可尝试。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / 'downloaded.mp4'
            video.write_bytes(b'fixture')
            cookie = root / 'runtime/cookies/example.com.txt'
            cookie.parent.mkdir(parents=True)
            cookie.write_text('fixture', encoding='utf-8')
            module = MagicMock()
            module.utils.DownloadError = RuntimeError
            loader = module.YoutubeDL.return_value.__enter__.return_value
            loader.extract_info.return_value = {'id': 'fixture'}
            loader.prepare_filename.return_value = str(video)
            worker = videoDownloader({'maxSeconds': 12}, root / 'media', {'sites': ['example.com']}, root=root)
            with patch.dict(sys.modules, {'yt_dlp': module}), patch('socket.getaddrinfo',
                    return_value=[(2, 1, 6, '', ('93.184.216.34', 443))]):
                self.assertEqual(worker.fetch('https://video.example.com/demo'), str(video))
                options = module.YoutubeDL.call_args.args[0]
                self.assertEqual(options['cookiefile'], str(cookie))
                self.assertIsNone(options['match_filter']({'duration': 12}))
                self.assertIsNotNone(options['match_filter']({'duration': 13}))
                cookie.unlink()
                worker.fetch('https://example.com/demo')
                self.assertIsNone(module.YoutubeDL.call_args.args[0]['cookiefile'])

    def test_login_failure_is_explicit_and_sanitized(self):
        """无参数；站点要求登录时只提示配置服务器Cookie，不泄露下载器内部详情。"""
        with tempfile.TemporaryDirectory() as folder:
            module = MagicMock()
            module.utils.DownloadError = RuntimeError
            module.YoutubeDL.return_value.__enter__.return_value.extract_info.side_effect = RuntimeError('login private detail')
            with patch.dict(sys.modules, {'yt_dlp': module}), patch('socket.getaddrinfo',
                    return_value=[(2, 1, 6, '', ('93.184.216.34', 443))]):
                with self.assertRaises(LoginRequired) as error:
                    videoDownloader({}, folder).fetch('https://example.com/video')
            self.assertNotIn('private detail', str(error.exception))

    def test_private_target_rejected_before_download(self):
        """无参数；初始视频URL仍校验全部DNS地址，不以下载模式放开私网。"""
        with patch('socket.getaddrinfo', return_value=[(2, 1, 6, '', ('127.0.0.1', 443))]):
            with self.assertRaisesRegex(ValueError, '内网'):
                videoDownloader({}, '.').fetch('https://example.com/video')
