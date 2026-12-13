"""功能：验证主动宿主停止时等待旧线程与HTTP请求，独占锁不提前让位。
实现：事件闸门阻塞真实线程，模型/终端为替身；只使用临时目录和回环端口。
注册参数：无。
"""
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from proactive.MemoryTickScheduler import MemoryTickScheduler
from proactive.ProactiveResearchTick import ProactiveResearchTick

from kernel.process.ServiceLease import ServiceLease
from presenceState.StateMonitor import StateMonitor
from proactive.ActivationRuntime import ActivationRuntime


class ProactiveDrainTests(unittest.TestCase):
    """停止不是只发信号：后台工作完成前不得释放实例所有权。"""

    def test_research_and_memory_stop_drain_inflight_work(self):
        """无参数；真实后台线程被阻塞时停止须等待，退出后不得继续访问已释放数据。"""
        for kind in (MemoryTickScheduler, ProactiveResearchTick):
            with self.subTest(runtime=kind.__name__), TemporaryDirectory() as root:
                runtime = kind(root)
                entered, release, stopped = threading.Event(), threading.Event(), threading.Event()

                def work():
                    """无参数；模拟尚未完成的所属服务HTTP请求。"""
                    entered.set()
                    if not release.wait(10):
                        raise RuntimeError('fixture gate timeout')

                def stop():
                    """无参数；记录实际stop返回，不能在工作线程之前返回。"""
                    runtime.stop()
                    stopped.set()

                with patch.object(runtime, 'run_once', side_effect=work), \
                        patch.dict('os.environ', {'DSH_PROACTIVE_ENABLED': '1'}):
                    runtime.start()
                    closer = threading.Thread(target=stop)
                    try:
                        self.assertTrue(entered.wait(3))
                        closer.start()
                        self.assertFalse(stopped.wait(.15))
                        self.assertTrue(runtime.thread.is_alive())
                    finally:
                        release.set()
                        if closer.ident:
                            closer.join(5)
                        runtime.stop()
                    self.assertTrue(stopped.is_set())
                    self.assertFalse(runtime.thread.is_alive())

    def test_state_monitor_waits_for_blocked_tick_before_stop_returns(self):
        """停止等待正在写入的轮次；调用返回后旧线程已结束，不再留下迟到写入。"""
        with TemporaryDirectory() as root:
            routes = Mock()
            routes.load_config.return_value = {'devices': []}
            entered, release, stopped = threading.Event(), threading.Event(), threading.Event()
            monitor = StateMonitor(root, routes, config={})
            output = Path(root) / 'completed.txt'

            def tick(_now):
                """_now为本轮时刻；模拟耗时取证后落盘，不调用真实工具。"""
                entered.set()
                if not release.wait(5):
                    raise RuntimeError('fixture gate timeout')
                output.write_text('finished', encoding='utf-8')

            def stop():
                """无参数；记录公开stop真正返回的时刻。"""
                monitor.stop()
                stopped.set()

            with patch('presenceState.StateMonitor.ScreenTerminal'), patch.object(monitor, '_tick', side_effect=tick):
                monitor.start()
                closer = threading.Thread(target=stop)
                try:
                    self.assertTrue(entered.wait(3))
                    closer.start()
                    self.assertTrue(monitor._stop.wait(3))
                    self.assertFalse(stopped.wait(.1))
                    self.assertTrue(monitor._thread.is_alive())
                finally:
                    release.set()
                    if closer.ident:
                        closer.join(5)
                    monitor.stop()
                self.assertTrue(stopped.is_set())
                self.assertFalse(monitor._thread.is_alive())
                self.assertEqual(output.read_text(), 'finished')

    def test_activation_waits_for_observation_and_can_restart_one_worker(self):
        """观察未返回时stop不能完成；收尾后重新启动只创建一个有效线程。"""
        with TemporaryDirectory() as root:
            registry = Mock()
            registry.get_service.return_value = {'baseURL': 'http://127.0.0.1:1/v1'}
            runtime = ActivationRuntime(root, registry=registry, routes=Mock())
            entered, release, stopped = threading.Event(), threading.Event(), threading.Event()

            def tick(_cfg):
                """_cfg为本轮配置；模拟观察模型延迟。"""
                entered.set()
                if not release.wait(5):
                    raise RuntimeError('fixture gate timeout')

            def stop():
                """无参数；调用实际运行时停止并报告返回。"""
                runtime.stop()
                stopped.set()

            with patch.object(runtime.initiative, 'load_config', return_value={}), \
                    patch.object(runtime.initiative, 'tick_once', side_effect=tick):
                runtime.start()
                old = runtime.initiative.thread
                closer = threading.Thread(target=stop)
                try:
                    self.assertTrue(entered.wait(3))
                    closer.start()
                    self.assertTrue(runtime.initiative.stop.wait(3))
                    self.assertFalse(stopped.wait(.1))
                finally:
                    release.set()
                    if closer.ident:
                        closer.join(5)
                    runtime.stop()
                self.assertFalse(old.is_alive())
                runtime.start()
                try:
                    self.assertIsNot(old, runtime.initiative.thread)
                    new = runtime.initiative.thread
                    runtime.start()
                    self.assertIs(new, runtime.initiative.thread)
                finally:
                    runtime.stop()
                self.assertFalse(new.is_alive())

    def test_host_keeps_lease_until_inflight_http_request_finishes(self):
        """真实HTTP请求阻塞时关闭服务，旧请求完成前独占锁不可被新宿主获得。"""
        from ProactiveListeningTests import ProactiveListeningTests
        fixture = ProactiveListeningTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        entered, release = threading.Event(), threading.Event()
        results, errors = [], []

        def handle(_body):
            """_body为已经完整读取的请求；模拟所属路由操作正在收尾。"""
            entered.set()
            if not release.wait(5):
                raise RuntimeError('fixture gate timeout')
            return {'ok': True, 'route': {'mode': 'qq'}}

        def request():
            """无参数；从真实客户端发请求，收集线程异常供主线程断言。"""
            try:
                results.append(fixture.client.audio_route({'action': 'status'}))
            except Exception as error:
                errors.append(error)

        fixture.runtime.routes.handle_request.side_effect = handle
        caller = threading.Thread(target=request)
        closer = threading.Thread(target=fixture.service.stop)
        caller.start()
        try:
            self.assertTrue(entered.wait(3))
            closer.start()
            self.assertTrue(fixture.service.stop_event.wait(3))
            closer.join(1)
            try:
                unexpected = ServiceLease(fixture.service.root / 'runtime/proactive.lock').acquire()
            except RuntimeError as error:
                self.assertIn('另一个实例', str(error))
            else:
                unexpected.close()
                self.fail('旧HTTP请求尚未完成，宿主锁却已释放')
        finally:
            release.set()
            caller.join(5)
            if closer.ident:
                closer.join(5)
        self.assertEqual(errors, [])
        self.assertTrue(results[0]['ok'])
        lease = None
        for _ in range(300):
            try:
                lease = ServiceLease(fixture.service.root / 'runtime/proactive.lock').acquire()
                break
            except RuntimeError:
                threading.Event().wait(.01)
        self.assertIsNotNone(lease, '旧HTTP线程结束后宿主仍未释放锁')
        lease.close()
