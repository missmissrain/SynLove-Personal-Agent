"""功能：验证终端新指令在线准入只服从Facts，旧请求回执不依赖再次准入。
实现：真实Facts/管理HTTP和SQLite、临时签名身份；不连接设备或执行用户命令。
注册参数：无；每例独立目录与随机回环端口。
"""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from facts.DeviceFactStore import DeviceFactStore
from facts.FactsClient import FactsClient
from facts.FactsService import FactsService
from kernel.terminal.DeviceIdentity import DeviceIdentity
from kernel.transport.BoundedHttpServer import BoundedHttpServer
from kernel.transport.HttpJson import JsonHttpClient
from terminalService.fleetService.TerminalAdminHandler import TerminalAdminHandler
from terminalService.fleetService.TerminalManager import TerminalManager
from terminalService.fleetService.VoicePlaybackRouter import VoicePlaybackRouter
from terminalService.TerminalRuntime import TerminalRuntime


class TerminalFactsAdmissionTests(unittest.TestCase):
    """状态事实与设备清单的冲突必须由明确所有者裁决。"""

    def setUp(self):
        """无参数；登记一台只支持probe的隔离设备，启动独立Facts与终端管理HTTP。"""
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name)
        self.manager=TerminalManager({'runtimeDir':str(root/'terminal'),'keyPath':str(root/'Server.pem'),
                                     'voiceGatewayURL':'http://127.0.0.1:1'})
        self.addCleanup(self.manager.close)
        identity=DeviceIdentity(root/'Device.pem')
        pair=self.manager.store.create_pair({'deviceId':'fixturePc','kind':'windows','transport':'direct'})
        self.manager.store.pair_device({'pairCode':pair['pairCode'],'publicKey':identity.public_key()})
        self.refresh_transport()
        self.facts=FactsService(root,port=0,device_store=DeviceFactStore(root/'facts.sqlite'),
                                devices=self.manager.registry.observations)
        self.facts.refresh_devices()
        worker=threading.Thread(target=self.facts.serve_forever,daemon=True)
        worker.start()
        deadline=time.monotonic()+5
        while self.facts.server is None and time.monotonic()<deadline:
            time.sleep(.01)
        self.assertIsNotNone(self.facts.server)
        self.addCleanup(self.stop_server,self.facts.server,worker)
        self.manager.device_facts=FactsClient('http://127.0.0.1:%d'%self.facts.server.server_port).devices
        admin=BoundedHttpServer(('127.0.0.1',0),TerminalAdminHandler)
        admin.daemon_threads=False
        admin.manager,admin.token=self.manager,'fixture-admin'
        thread=threading.Thread(target=admin.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(self.stop_server,admin,thread)
        self.http=JsonHttpClient('http://127.0.0.1:%d'%admin.server_port,token=admin.token)
        self.admin,self.admin_thread=admin,thread

    def stop_server(self,server,thread):
        """server/thread为本例拥有的HTTP宿主；等待退出后才释放SQLite及临时目录。"""
        server.shutdown()
        server.server_close()
        thread.join(5)

    def refresh_transport(self):
        """无参数；只刷新终端原始观测，不生成online结论。"""
        self.manager.store.refresh_local_device('fixturePc','fixture-boot','Windows',['device.probe'])

    def command(self,key):
        """key为本例固定十六进制ID；只生成无副作用probe指令。"""
        return {'deviceId':'fixturePc','command':{'id':key,'type':'probe'}}

    def test_facts_online_is_not_overruled_by_raw_timestamp(self):
        """Facts已确认在线时，终端原始lastSeen变零不得再做第二套在线裁决。"""
        self.manager.store.release_local_device('fixturePc','fixture-boot')
        reply=self.http.request_json('POST','/v1/commands',self.command('a'*32))
        self.assertEqual(reply,{'ok':True,'id':'a'*32})
        self.assertEqual(self.manager.store.command_result('a'*32)['state'],'queued')

    def test_facts_offline_rejects_even_if_transport_was_just_refreshed(self):
        """Facts明确离线后，终端新鲜原始心跳不能静默覆盖所属服务结论。"""
        self.manager.store.release_local_device('fixturePc','fixture-boot')
        self.facts.refresh_devices()
        self.refresh_transport()
        status,body=self.http.request_response('POST','/v1/commands',
            json.dumps(self.command('b'*32)).encode(),accept_errors=True)
        self.assertEqual(status,400)
        self.assertIn('目标设备离线',body.decode('utf-8'))
        with self.assertRaisesRegex(ValueError,'指令不存在'):
            self.manager.store.command_result('b'*32)

    def test_missing_facts_blocks_new_requests_but_preserves_retry_receipt(self):
        """已受理ID在Facts失联后仍可恢复；新ID503，冲突正文400，均不增加排队指令。"""
        original=self.command('c'*32)
        self.assertEqual(self.http.request_json('POST','/v1/commands',original)['id'],'c'*32)
        self.facts.device_store=None
        self.assertEqual(self.http.request_json('POST','/v1/commands',original)['id'],'c'*32)
        status,body=self.http.request_response('POST','/v1/commands',json.dumps(self.command('d'*32)).encode(),accept_errors=True)
        self.assertEqual(status,503)
        self.assertEqual(json.loads(body)['code'],'facts_unavailable')
        conflict={**original,'command':{**original['command'],'params':{'different':True}}}
        self.assertEqual(self.http.request_response('POST','/v1/commands',json.dumps(conflict).encode(),accept_errors=True)[0],400)
        with self.assertRaisesRegex(ValueError,'指令不存在'):
            self.manager.store.command_result('d'*32)

    def test_voice_router_cannot_bypass_manager_admission(self):
        """缺少统一管理器回调时语音路由拒绝构造，不回退私有仓储入队。"""
        with self.assertRaisesRegex(ValueError,'统一准入'):
            VoicePlaybackRouter(self.manager.store,resolver=lambda _: {})

    def test_stop_waits_for_admitted_http_before_closing_database(self):
        """在途Facts请求阻塞时停止不能先关SQLite，放行后原请求完成且停止回收线程。"""
        runtime=TerminalRuntime(Path(self.temp.name))
        runtime.http,runtime.http_thread,runtime.manager=self.admin,self.admin_thread,self.manager
        self.admin.stop_event=runtime.stopped
        original=self.manager.device_facts
        entered,release,stopped=threading.Event(),threading.Event(),threading.Event()
        replies=[]

        def snapshot():
            """无参数；仅阻塞本例Facts读取，放行后仍由真实FactsHTTP返回结论。"""
            entered.set()
            if not release.wait(10):
                raise TimeoutError('fixture gate timeout')
            return original()

        def request():
            """无参数；模拟已进入终端管理器的新指令。"""
            try:
                replies.append(self.http.request_json('POST','/v1/commands',self.command('e'*32)))
            except Exception as error:
                replies.append(type(error).__name__)

        def close():
            """无参数；记录真实停止返回，不能早于在途请求。"""
            runtime.close_runtime()
            stopped.set()

        self.manager.device_facts=snapshot
        requester=threading.Thread(target=request)
        closer=threading.Thread(target=close)
        requester.start()
        try:
            self.assertTrue(entered.wait(3))
            closer.start()
            self.assertTrue(runtime.stopped.wait(3))
            self.assertFalse(stopped.wait(.15))
            self.assertEqual(self.manager.store.get_device('fixturePc')['id'],'fixturePc')
        finally:
            release.set()
            requester.join(5)
            if closer.ident:
                closer.join(5)
        self.assertTrue(stopped.is_set())
        self.assertEqual(replies,[{'ok':True,'id':'e'*32}])
        self.assertFalse(self.admin_thread.is_alive())
        runtime.close_runtime()

    def test_stopping_service_rejects_new_admission_with_explicit_code(self):
        """停止信号已发出但监听尚在时，新写入503且不得持久创建命令。"""
        self.admin.stop_event=threading.Event()
        self.admin.stop_event.set()
        status,body=self.http.request_response('POST','/v1/commands',json.dumps(self.command('f'*32)).encode(),accept_errors=True)
        self.assertEqual(status,503)
        self.assertEqual(json.loads(body)['code'],'service_stopping')
        with self.assertRaisesRegex(ValueError,'指令不存在'):
            self.manager.store.command_result('f'*32)


if __name__=='__main__':
    unittest.main()
