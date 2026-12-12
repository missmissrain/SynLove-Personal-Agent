"""功能：验证模型音频流可以被调用方取消。
实现：注入有界 PCM 假流，确认取消时关闭响应且不等待后续分片。
注册参数：无；不访问真实 TTS。
"""
import threading
import time
import unittest
from unittest.mock import Mock

from kernel.transport.ServiceClient import ServiceClient


class ModelStreamingCancelTests(unittest.TestCase):
    """检查 TTS 流式响应的取消契约。"""

    def test_cancel_event_closes_stream_and_returns_state(self):
        """取消事件触发后返回 cancelled=true，底层关闭函数必须执行。"""
        client = ServiceClient.__new__(ServiceClient)
        client.config = {"model": "fixture", "voice": "default", "streamFormat": "pcm"}
        closed = Mock()
        event = threading.Event()

        def chunks():
            yield b"first"
            event.set()
            yield b"second"

        headers = Mock()
        headers.get_content_type.return_value = "audio/pcm"
        headers.get.side_effect = lambda key, default=None: default
        client.request_stream = Mock(return_value=(chunks(), headers, closed))
        result = client.synthesize_stream("你好", cancel_event=event)
        self.assertTrue(result["cancelled"])
        self.assertEqual(result["bytes"], 5)
        closed.assert_called_once_with()

    def test_cancel_interrupts_blocking_read(self):
        """读取下一帧阻塞时，取消监视仍应关闭响应并尽快返回。"""
        client = ServiceClient.__new__(ServiceClient)
        client.config = {"model": "fixture", "voice": "default", "streamFormat": "pcm"}
        event = threading.Event()
        released = threading.Event()

        class BlockingStream:
            """模拟等待网络下一帧、由 close 释放的响应迭代器。"""
            def __iter__(self):
                return self

            def __next__(self):
                if not released.wait(1):
                    raise AssertionError("测试流未被取消释放")
                raise StopIteration

        def close():
            released.set()

        headers = Mock()
        headers.get_content_type.return_value = "audio/pcm"
        headers.get.side_effect = lambda key, default=None: default
        client.request_stream = Mock(return_value=(BlockingStream(), headers, close))
        result_box = []
        worker = threading.Thread(target=lambda: result_box.append(
            client.synthesize_stream("你好", cancel_event=event)))
        worker.start()
        time.sleep(0.03)
        event.set()
        worker.join(1)
        self.assertFalse(worker.is_alive())
        self.assertTrue(result_box[0]["cancelled"])


if __name__ == "__main__":
    unittest.main()
