"""功能：验证受保护Harness网页的精确认证挑战及Core会话身份联合就绪。
实现：真实回环HTTP，普通401和错误服务身份均拒绝；不关闭认证，不创建Agent或请求模型。
注册参数：无；端口随机，无私有配置或真实平台通信。
"""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from types import SimpleNamespace
from coreService.CoreReadiness import CoreReadiness
from kernel.transport.BoundedHttpServer import BoundedHttpServer
from kernel.transport.HttpJson import JsonHttpClient


class CoreReadinessTests(unittest.TestCase):
    """认证拒绝和应用就绪不是同一结论，必须校验具体协议。"""

    def test_protected_harness_requires_exact_challenge_and_companion_identity(self):
        """无参数；专属401加正确会话身份可就绪，通用401或其他服务不能被误认。"""
        class Handler(BaseHTTPRequestHandler):
            """最小Harness认证挑战和Core轻量健康身份，不提供任何业务写接口。"""

            def do_GET(self):
                """无参数；网页始终401，健康身份按本轮测试设置返回。"""
                if self.path=='/':
                    status,data=401,self.server.challenge
                else:
                    status,data=200,json.dumps(self.server.identity).encode('utf-8')
                self.send_response(status)
                self.send_header('Content-Length',str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self,*_args):
                """_args为访问日志；测试不记录内容。"""
                return

        server=BoundedHttpServer(('127.0.0.1',0),Handler)
        server.challenge=b'dsh web authentication required; reopen the URL printed by dsh web.\n'
        server.identity={'ok':True,'service':'core-conversation','protocol':1}
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        base='http://127.0.0.1:%d'%server.server_port
        registry=SimpleNamespace(get_service=lambda name:{'webURL':base} if name=='core' else {'baseURL':base})
        ready=CoreReadiness(registry)
        try:
            self.assertEqual(ready.snapshot(),{'harness':True,'conversation':True})
            self.assertTrue(ready.check_ready())
            self.assertEqual(JsonHttpClient(base).request_response('GET','/',accept_errors=True)[0],401)
            server.challenge=b'unauthorized'
            self.assertEqual(ready.snapshot(),{'harness':False,'conversation':True})
            self.assertFalse(ready.check_ready())
            server.challenge=b'dsh web authentication required; reopen the URL printed by dsh web.\n'
            server.identity={'ok':True,'service':'unexpected','protocol':1}
            self.assertEqual(ready.snapshot(),{'harness':True,'conversation':False})
            self.assertFalse(ready.check_ready())
        finally:
            server.shutdown()
            server.server_close()
            worker.join(5)


if __name__=='__main__':
    unittest.main()
