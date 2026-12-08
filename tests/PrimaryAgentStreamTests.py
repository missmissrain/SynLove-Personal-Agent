"""功能：验证主人格语音迁移的首包、分块和错误传播。

实现：本机 TCP 服务控制确认和最终事件的发送顺序，假流覆盖中文拆包与回调失败。
注册参数：无，临时端口与线程在每次测试后关闭。
"""

import json
import socket
import threading
import unittest
from unittest.mock import Mock

from voice.primaryAgentClient import PrimaryAgentClient


class PrimaryAgentStreamTests(unittest.TestCase):
    """确认流式传输在真实 HTTP 与任意字节分块下都保持原协议。"""

    def test_ack_arrives_before_final_is_sent(self):
        """无参数；服务器等待客户端确认回调后才发送最终结果，检验首包及时交付。"""
        ack = threading.Event()
        failures = []
        received = []
        with socket.socket() as server:
            server.bind(('127.0.0.1', 0))
            server.listen(1)
            server.settimeout(4)

            def serve():
                """无参数；接收语音请求，先发确认并等待回调，再关闭最终响应。"""
                try:
                    conn, _ = server.accept()
                    with conn, conn.makefile('rb') as reader:
                        received.append(reader.readline())
                        headers = {}
                        while True:
                            line = reader.readline()
                            if line == b'\r\n':
                                break
                            key, value = line.decode().split(':', 1)
                            headers[key.lower()] = value.strip()
                        received.append(headers)
                        reader.read(int(headers.get('content-length', 0)))
                        conn.sendall(b'HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n')
                        conn.sendall(b'data: {"type":"ack","text":"accepted"}\n\n')
                        if not ack.wait(2):
                            raise AssertionError('首个确认事件在最终回复前未交付')
                        conn.sendall(b'data: {"type":"final","reply":"done"}\n\n')
                except Exception as error:
                    failures.append(error)

            worker = threading.Thread(target=serve, daemon=True)
            worker.start()
            try:
                client = PrimaryAgentClient('http://127.0.0.1:%d' % server.getsockname()[1], timeout=4)
                self.assertEqual(client.ask_agent_stream('测试', 'session', on_ack=lambda *_: ack.set()), 'done')
            finally:
                worker.join(5)
            self.assertFalse(worker.is_alive())
        self.assertEqual(failures, [])
        self.assertEqual(received[1]['accept'], 'text/event-stream')

    def test_chinese_byte_splits_and_missing_final_newline(self):
        """无参数；每次只交付一个字节，确认中文、多个事件及无尾换行最终事件均正确。"""
        client = PrimaryAgentClient("http://127.0.0.1:1")
        wire = ('data: ' + json.dumps({'type': 'ack', 'text': '收到啦'}, ensure_ascii=False) + '\n\n'
                + 'data: ' + json.dumps({'type': 'final', 'reply': '完成了'}, ensure_ascii=False)).encode()
        close = Mock()
        client.client.request_stream = Mock(return_value=(iter(bytes([byte]) for byte in wire),
                                                        {'Content-Type': 'text/event-stream'}, close))
        events = []
        self.assertEqual(client.ask_agent_stream('测试', 's', on_event=events.append), '完成了')
        self.assertEqual(events[0]['text'], '收到啦')
        close.assert_called_once_with()

    def test_json_fallback_returns_reply_and_closes(self):
        """无参数；非流式服务返回 JSON 时正常交付确认、回复并关闭连接。"""
        client = PrimaryAgentClient("http://127.0.0.1:1")
        close = Mock()
        client.client.request_stream = Mock(return_value=(iter([b'{"ok":true,"ack":"yes","reply":"done"}']),
                                                        {'Content-Type': 'application/json'}, close))
        ack = Mock()
        self.assertEqual(client.ask_agent_stream('测试', 's', on_ack=ack), 'done')
        ack.assert_called_once()
        close.assert_called_once_with()

    def test_callback_failure_is_preserved(self):
        """无参数；最终事件回调报错时保留异常，同时关闭连接。"""
        client = PrimaryAgentClient("http://127.0.0.1:1")
        close = Mock()
        client.client.request_stream = Mock(return_value=(iter([b'data: {"type":"final","reply":"done"}\n']),
                                                        {'Content-Type': 'text/event-stream'}, close))
        with self.assertRaisesRegex(ValueError, 'callback failed'):
            client.ask_agent_stream('测试', 's', on_event=Mock(side_effect=ValueError('callback failed')))
        close.assert_called_once_with()

    def test_stream_failure_after_final_is_preserved(self):
        """无参数；最终事件后连接仍失败时保留网络异常，避免 finally 返回覆盖故障。"""
        def chunks():
            """无参数；先交付最终事件，再模拟连接损坏。"""
            yield b'data: {"type":"final","reply":"done"}\n'
            raise ConnectionError('stream failed')

        client = PrimaryAgentClient("http://127.0.0.1:1")
        close = Mock()
        client.client.request_stream = Mock(return_value=(chunks(), {'Content-Type': 'text/event-stream'}, close))
        with self.assertRaisesRegex(ConnectionError, 'stream failed'):
            client.ask_agent_stream('测试', 's')
        close.assert_called_once_with()
