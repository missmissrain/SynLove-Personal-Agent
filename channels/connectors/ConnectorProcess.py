"""功能：Channels独占协议子进程、私有配置和有界并发管道。
实现：通过ProcessManager启动Node；按请求号关联回执、取消和退出失败，不回显凭据。
注册参数：root为服务根，最多16个在途请求；默认操作等待120秒，超时只取消同一请求。
"""
import hashlib
import json
import os
import queue
import re
import shutil
import threading
import uuid
from pathlib import Path

from channels.WeixinCredentials import WeixinCredentials
from channels.QqCredentials import QqCredentials
from channels.ChannelProbeStore import ChannelProbeStore
from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.security.ServiceCredential import ServiceCredential
from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessSpec import ProcessSpec


class ConnectorProcess:
    """生命周期随Channels宿主，不创建额外业务服务或公开监听端口。"""

    instances = {}
    instance_lock = threading.RLock()

    @classmethod
    def for_root(cls, root):
        """root为所属服务根；同进程发送器与Gateway共用一个协议进程和令牌缓存。"""
        key = str(Path(root).resolve())
        with cls.instance_lock:
            current = cls.instances.get(key)
            if current is not None:
                with current.lock:
                    if not current.closed:
                        return current
            current = cls(root)
            cls.instances[key] = current
            return current

    def __init__(self, root):
        """root为主项目根；凭据由所属仓储即时读取，构造时不启动或联网。"""
        self.root = Path(root)
        self.manager = ProcessManager(self.root)
        self.probes = ChannelProbeStore(self.root)
        self.process = None
        self.config_id = ""
        self.lock = threading.RLock()
        self.pending_lock = threading.Lock()
        self.pending = {}
        self.slots = threading.BoundedSemaphore(16)
        self.closed = False
        self.readers = []
        self.stop_event = threading.Event()
        self.supervisor = None

    def start_runtime(self):
        """无参数；Channels独立维护协议子进程，Core未订阅时也能接收QQ消息。"""
        with self.lock:
            if self.closed:
                raise RuntimeError("Channels协议进程已关闭")
            if self.supervisor is not None:
                return
            self.supervisor = threading.Thread(target=self._maintain_runtime, daemon=True,
                                               name="ChannelsConnectorSupervisor")
            self.supervisor.start()

    def _maintain_runtime(self):
        """无参数；同一所属配置每五秒检查一次，失败仅输出类型，不泄漏凭据。"""
        while not self.stop_event.is_set():
            try:
                options, _ = self._options()
                if options.get("qq") or self.process is not None:
                    self._ensure_process()
            except Exception as error:
                if not self.stop_event.is_set():
                    print("channels_connector=waiting errorType=" + type(error).__name__, flush=True)
            self.stop_event.wait(5)

    def _options(self):
        """无参数；只在Channels内存组装协议配置，不向Core返回机器人密钥。"""
        store = WeixinCredentials(self.root)
        value = store.bootstrap()
        result = {}
        if value.get("token"):
            result["weixin"] = {"base_url": value.get("baseURL") or "https://ilinkai.weixin.qq.com",
                                "token": value["token"],
                                "cdn_base_url": value.get("cdnBaseURL") or "https://novac2c.cdn.weixin.qq.com/c2c"}
        qq = QqCredentials(self.root).read()
        if qq:
            catalog = ServiceCatalog(root=self.root)
            endpoint = catalog.get_service("channels")
            facts = catalog.get_service("facts")
            result["qq"] = {**qq, "baseUrl": endpoint.get("qqApiBaseURL") or "https://api.bot.qq.com"}
            result["facts"] = {"base_url": facts["baseURL"],
                               "api_key": ServiceCredential.resolve_key(facts) or "", "timeout_ms": 15000}
        return result, store.invalid_path

    def _ensure_process(self):
        """无参数；配置改变时精确回收旧实例，再经私有管道装配新实例。"""
        with self.lock:
            if self.closed:
                raise RuntimeError("Channels协议进程已关闭")
            options, marker = self._options()
            identity = hashlib.sha256(json.dumps(options, sort_keys=True).encode()).hexdigest()
            if self.process is not None and self.process.poll() is None and self.config_id == identity:
                return
            if self.process is not None:
                self._stop_process(self.process)
                self.process = None
            env = {**os.environ, "DSH_WEIXIN_TOKEN_MARKER": str(marker)}
            node = os.environ.get("CONSOLE_NODE") or shutil.which("node") or "node"
            child = self.manager.spawn(ProcessSpec("channel-connectors", [node, str(
                Path(__file__).with_name("ConnectorNode.ts"))], cwd=self.root, env=env,
                log_path=self.root / "runtime/channels/connectors.log", pipe_io=True))
            self.process = child
            self.readers = [thread for thread in self.readers if thread.is_alive()]
            reader = threading.Thread(target=self._read_loop, args=(child,), daemon=True,
                                      name="ChannelsConnectorReplies")
            self.readers.append(reader)
            reader.start()
            try:
                reply = self._exchange(child, "configure", options, uuid.uuid4().hex, 10)
                if reply.get("ok") is not True or not (reply.get("value") or {}).get("ready"):
                    raise RuntimeError("Channels协议进程配置失败")
                self.config_id = identity
            except Exception:
                self._stop_process(child)
                self.process = None
                raise

    def _stop_process(self, child):
        """child为本实例启动的协议进程；先有界释放平台租约，失败仍精确回收进程树。"""
        try:
            if child.poll() is None:
                reply = self._exchange(child, "shutdown", {}, uuid.uuid4().hex, 5)
                if not reply.get("ok"):
                    print("channels_connector=shutdown_unconfirmed", flush=True)
        except (OSError, ValueError, RuntimeError, TimeoutError):
            print("channels_connector=shutdown_unconfirmed", flush=True)
        finally:
            self.manager.stop("channel-connectors", tree=True)

    def _read_loop(self, child):
        """child为已登记进程；仅解析JSON行，退出后使该实例所有等待请求显式失败。"""
        failure = "ConnectorExited"
        try:
            for raw in iter(child.stdout.readline, b""):
                try:
                    value = json.loads(raw)
                    if isinstance(value, dict) and value.get("kind") == "probe":
                        try:
                            self.probes.append_events([value["event"]])
                        except (ValueError, OSError, KeyError):
                            print("channels_probe=write_failed", flush=True)
                        continue
                    key = value.get("id")
                    with self.pending_lock:
                        entry = self.pending.get(key)
                    if entry is not None and entry[0] is child:
                        entry[1].put_nowait(value)
                except queue.Full:
                    continue
                except (ValueError, TypeError, AttributeError):
                    failure = "ConnectorProtocolError"
                    break
        except (OSError, ValueError):
            failure = "ConnectorReadFailed"
        finally:
            with self.pending_lock:
                entries = [entry for entry in self.pending.values() if entry[0] is child]
            for _, result in entries:
                try:
                    result.put_nowait({"ok": False, "errorType": failure})
                except queue.Full:
                    pass
            with self.lock:
                if self.process is child:
                    self.manager.stop("channel-connectors", tree=True)
                    self.process = None
            for stream in (child.stdin, child.stdout):
                try:
                    stream.close()
                except OSError:
                    pass

    def _write(self, child, value):
        """child/value为所属子进程及管道消息；写锁避免并发JSON交错。"""
        with self.lock:
            if child.poll() is not None:
                raise RuntimeError("Channels协议进程已退出")
            child.stdin.write((json.dumps(value, ensure_ascii=False) + "\n").encode("utf-8"))
            child.stdin.flush()

    def _exchange(self, child, action, args, key, timeout):
        """参数为实例、固定动作、正文、请求号和期限；只关联本实例回执，不重做写操作。"""
        result = queue.Queue(maxsize=1)
        with self.pending_lock:
            if key in self.pending:
                raise RuntimeError("Channels请求仍在执行")
            self.pending[key] = child, result
        try:
            self._write(child, {"id": key, "action": action, "args": args})
            try:
                value = result.get(timeout=timeout)
            except queue.Empty:
                self._write(child, {"id": uuid.uuid4().hex, "action": "cancel", "target": key})
                raise TimeoutError("Channels协议操作超时") from None
            if not isinstance(value, dict) or not isinstance(value.get("ok"), bool):
                raise RuntimeError("Channels协议回执无效")
            return value
        finally:
            with self.pending_lock:
                self.pending.pop(key, None)

    def call(self, action, args, key, timeout=120):
        """action/args/key为已鉴权调用的动作、参数和稳定请求号；不支持任意方法或命令。"""
        allowed = {"get_updates", "send_message_with_retry", "notify_start", "notify_stop", "download_media", "send_image"}
        actions = {"weixin." + name for name in allowed} | {
            "qq.start", "qq.poll", "qq.ack", "qq.send_text", "qq.send_media", "qq.send_official", "qq.bot_status",
            "qq.enqueue", "qq.delivery_status"}
        if (action not in actions or not isinstance(args, dict) or
                not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", key)):
            raise ValueError("Channels协议请求无效")
        if not self.slots.acquire(blocking=False):
            raise RuntimeError("Channels协议请求队列已满")
        try:
            self._ensure_process()
            return self._exchange(self.process, action, args, key, timeout)
        finally:
            self.slots.release()

    def cancel(self, key):
        """key为原请求号；只取消已登记实例上的对应操作，不广播给其他设备或进程。"""
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", key):
            raise ValueError("Channels取消请求号无效")
        with self.pending_lock:
            entry = self.pending.get(key)
        if entry is not None:
            self._write(entry[0], {"id": uuid.uuid4().hex, "action": "cancel", "target": key})
        return {"ok": True}

    def close(self):
        """无参数；拒绝新请求，精确结束所属进程并唤醒等待者。"""
        self.stop_event.set()
        with self.lock:
            self.closed = True
            if self.process is not None:
                self._stop_process(self.process)
                self.process = None
            readers = list(self.readers)
        with self.instance_lock:
            key = str(self.root.resolve())
            if self.instances.get(key) is self:
                self.instances.pop(key)
        if self.supervisor is not None and self.supervisor is not threading.current_thread():
            self.supervisor.join(timeout=15)
        for reader in readers:
            if reader is not threading.current_thread():
                reader.join(timeout=3)
