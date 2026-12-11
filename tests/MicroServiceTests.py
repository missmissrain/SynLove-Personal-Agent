"""微服务隔离回归。使用临时目录、随机端口和假业务验证协议，不调用模型、不发送平台消息。"""

import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from microServices.ArtifactStore import ArtifactStore
from kernel.storage.OperationRepository import OperationRepository
from microServices.ServiceHost import ServiceHost
from kernel.process.ServiceLease import ServiceLease
from microServices.ServiceManager import ServiceManager
from kernel.transport.ServiceTransport import ServiceTransport
from kernel.registry.ServiceCatalog import ServiceCatalog


class MicroServiceTests(unittest.TestCase):
    """验证迁移期视频/抓取宿主的网络与操作状态；提醒业务由统一插件套件覆盖。"""

    def test_rejected_unicode_post_keeps_401_without_running_business(self):
        """无参数；大小JSON鉴权失败稳定保留401，不执行提交、不误报为传输失败。"""
        wrong = ServiceTransport({**self.cfg, 'apiKeyEnv': 'SYNLOVE_WRONG_TEST_KEY'})
        with patch.dict(os.environ, {'SYNLOVE_WRONG_TEST_KEY': 'wrong'}), patch.object(self.host, 'submit') as submit:
            for count in (1, 50000, 300000):
                raw = json.dumps({'text': '欣' * count}, ensure_ascii=False).encode('utf-8')
                for _ in range(4):
                    with self.assertRaisesRegex(RuntimeError, '401'):
                        wrong.request('POST', '/rpc', raw)
        submit.assert_not_called()

    def setUp(self):
        """无参数；创建临时配置和独立HTTP服务器，不运行后台调度。"""
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = self.root / "serviceConfig.json"
        self.config.write_text(json.dumps({"version": 1, "services": {"crawler": {
            "baseURL": "http://127.0.0.1:1/v1", "management": "external",
            "timeoutSeconds": 5, "background": False, "apiKeyEnv": "SYNLOVE_TEST_KEY",
            "dataDir": str(self.root / "state")}}}), encoding="utf-8")
        self.env = patch.dict(os.environ, {"SYNLOVE_TEST_KEY": "isolated-test-key"})
        self.env.start()
        self.registry = ServiceCatalog(self.config)
        self.host = ServiceHost("crawler", self.registry)
        self.thread = threading.Thread(target=self.host.serve, args=("127.0.0.1", 0), daemon=True)
        self.thread.start()
        for _ in range(100):
            if self.host.server:
                break
            time.sleep(0.01)
        port = self.host.server.server_address[1]
        self.cfg = {**self.registry.get_service("crawler"), "baseURL": f"http://127.0.0.1:{port}/v1"}
        self.client = ServiceTransport(self.cfg)

    def tearDown(self):
        """无参数；等待服务与业务进程退出，关闭锁后清理临时目录。"""
        self.host.server.shutdown()
        self.thread.join(20)
        self.assertFalse(self.thread.is_alive())
        self.env.stop()
        self.temp.cleanup()

    def test_health_identity(self):
        """无参数；健康检查验证服务名和协议版本。"""
        data = json.loads(self.client.request("GET", "/health"))
        self.assertEqual(data["service"], "crawler")
        self.assertEqual(data["protocol"], 1)

    def test_authentication(self):
        """无参数；错误密钥不能查询服务或操作数据库。"""
        with patch.dict(os.environ, {"SYNLOVE_TEST_KEY": "wrong"}):
            with self.assertRaisesRegex(RuntimeError, "401"):
                self.client.request("GET", "/health")

    def test_duplicate_requests(self):
        """无参数；重复提交同一目录请求返回相同持久回执。"""
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        first = self.client.call(message, "same-request")
        second = self.client.call(message, "same-request")
        self.assertEqual(first, second)

    def test_reused_id_with_different_body(self):
        """无参数；同ID不同内容在空闲或忙碌时都不能复用结果。"""
        message = {"id": 1, "method": "tools/list"}
        self.client.call(message, "collision")
        with self.assertRaisesRegex(RuntimeError, "400"):
            self.client.call({"id": 2, "method": "tools/list"}, "collision")

    def test_file_roundtrip_and_traversal(self):
        """无参数；跨机文件内容往返一致，非法ID无法读取其他路径。"""
        path = self.root / "input.mp4"
        path.write_bytes(b"isolated-media")
        key = self.client.upload(path)
        self.assertEqual(self.client.download(key), b"isolated-media")
        with self.assertRaises(ValueError):
            self.host.files.resolve("../secrets.json")

    def test_busy_and_duplicate_inflight(self):
        """无参数；执行槽被占用时新任务返回429，同ID任务只返回原状态。"""
        self.host.store.begin("inflight", {"id": 1, "method": "tools/list"})
        self.host.slot.acquire()
        try:
            prior = self.host.submit({"requestId": "inflight", "message": {"id": 1, "method": "tools/list"}})
            self.assertEqual(prior["state"], "running")
            with self.assertRaises(BlockingIOError):
                self.host.submit({"requestId": "another", "message": {"id": 1, "method": "tools/list"}})
        finally:
            self.host.slot.release()

    def test_unknown_after_restart(self):
        """无参数；崩溃前未确认任务重启后标未知，不重新执行写操作。"""
        path = self.root / "operations.sqlite"
        store = OperationRepository(path)
        store.begin("interrupted", {"method": "tools/call"})
        self.assertEqual(OperationRepository(path).get("interrupted")["state"], "unknown")

    def test_lease_rejects_second_instance(self):
        """无参数；同一数据目录第二个服务进程不能取得状态所有权。"""
        lease = ServiceLease(self.host.state / "service.lock")
        with self.assertRaises(RuntimeError):
            lease.acquire()

    def test_external_never_starts_local(self):
        """无参数；外部端点失效时绝不拉起本机替代服务。"""
        with patch("subprocess.Popen") as spawn:
            with self.assertRaises(RuntimeError):
                ServiceManager(ROOT, self.registry).ensure_service("crawler")
            spawn.assert_not_called()

    def test_managed_remote_is_invalid(self):
        """无参数；配置不能把远程服务标为本机托管。"""
        config = json.loads(self.config.read_text())
        config["services"]["crawler"].update(baseURL="http://192.0.2.1:8796/v1", management="managed")
        self.config.write_text(json.dumps(config))
        with self.assertRaises(ValueError):
            ServiceCatalog(self.config).get_service("crawler")

    def test_malformed_protocol(self):
        """无参数；HTTP接口拒绝任意方法和缺失ID，不能运行隐藏管理方法。"""
        with self.assertRaisesRegex(RuntimeError, "400"):
            self.client.request("POST", "/rpc", json.dumps({
                "requestId": "unsafe", "message": {"method": "service/tick"}}).encode())


if __name__ == "__main__":
    unittest.main(verbosity=2)
