"""功能：事实服务的唯一客户端，主进程只通过它读写事实，不直接碰文件。

注册参数base_url显式覆盖服务根地址；默认地址/鉴权/超时来自ServiceCatalog，timeout可显式覆盖。
失败时抛出 RuntimeError，由调用方决定降级；本类不做本地兜底，避免出现第二事实源。
"""
from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.HttpJson import encode_json, decode_json
from kernel.transport.ServiceTransport import ServiceTransport


class FactsClient:
    """与事实服务通信的唯一入口。"""

    def __init__(self, base_url=None, timeout=None, root=None):
        """base_url为显式源站；timeout为秒；root为项目根，用于读取该根的ServiceCatalog。"""
        if base_url is None:
            registry = ServiceCatalog(root=root) if root is not None else ServiceCatalog()
            cfg = registry.get_service('facts')
        else:
            cfg = {
            'baseURL': base_url, 'timeoutSeconds': 3.0}
        cfg = {**cfg, 'baseURL': cfg['baseURL'].rstrip('/').removesuffix('/v1')}
        if timeout is not None:
            cfg['timeoutSeconds'] = float(timeout)
        self.transport = ServiceTransport(cfg)

    def presence(self, ttl=None):
        """ttl为可接受的最大年龄秒数；返回在场事实，失败抛 RuntimeError。"""
        path = "/v1/facts/presence"
        if ttl:
            path += "?ttl=%d" % int(ttl)
        return self._request("GET", path).get("value") or {}

    def write_presence(self, value, source="unknown"):
        """value为完整在场结论、source为写入方；整体覆写并返回写入结果。"""
        reply = self._request("POST", "/v1/facts/presence",
                              {"value": value or {}, "source": source})
        return reply.get("value") or {}

    def update_presence_section(self, section, values, source="unknown"):
        """section为子节名、values为字段；只更新该子节并返回最新事实。"""
        reply = self._request("POST", "/v1/facts/presence",
                              {"section": section, "values": values or {}, "source": source})
        return reply.get("value") or {}

    def listening(self):
        """无参数；返回监听目标事实。"""
        return self._request("GET", "/v1/facts/listening").get("value") or {}

    def stack_status(self):
        """无参数；读取 Facts 发布的整栈暂停结论，格式错误时显式失败。"""
        state = self._request("GET", "/v1/facts/stack")
        if not isinstance(state, dict) or not isinstance(state.get("paused"), bool):
            raise RuntimeError("整栈暂停结论无效")
        return state

    def request_stack_recovery(self, reason):
        """reason 为语义故障摘要；向 Facts 提交整栈恢复，不在调用方启动进程。"""
        return self._request("POST", "/v1/facts/stack/control",
                             {"action": "recover", "reason": reason[:120]})

    def pause_stack(self, reason, minutes=60):
        """reason/minutes为明确运维暂停原因和时长；持久化只在Facts执行。"""
        return self._request("POST", "/v1/facts/stack/pause",
                             {"reason": reason, "minutes": minutes, "persist": True})

    def startup_state(self, mode, revision=None):
        """mode为启动快照/检查/完成；revision为不透明版本，调用方不访问Facts私有暂停文件。"""
        value = self._request("POST", "/v1/facts/stack/startup", {"mode": mode, "revision": revision})
        if (not isinstance(value, dict) or value.get("ok") is not True or
                not isinstance(value.get("revision"), str) or len(value["revision"]) != 64 or
                any(not isinstance(value.get(key), bool) for key in ("stopped", "completed", "paused"))):
            raise RuntimeError("启动事实响应无效")
        return value

    def write_listening(self, value, source="unknown"):
        """value为完整监听状态；覆写并返回写入结果。"""
        reply = self._request("POST", "/v1/facts/listening",
                              {"value": value or {}, "source": source})
        return reply.get("value") or {}

    def devices(self):
        """无参数；读取 Facts 服务确认过的终端状态，不直接访问终端数据库。"""
        reply = self._request("GET", "/v1/facts/devices")
        if reply.get("service") != "facts" or reply.get("protocol") != 1:
            raise RuntimeError("终端事实协议版本不匹配")
        value = reply.get("value")
        if not isinstance(value, dict) or not isinstance(value.get("devices"), list):
            raise RuntimeError("终端事实格式无效")
        return value

    def channel(self, name):
        """name 为 qq、weixin 或 connections；读取通道状态。"""
        if name not in ("qq", "weixin", "connections"):
            raise ValueError("不支持的通道")
        return self._channel_value(self._request("GET", "/v1/facts/channels/" + name))

    def maintain_weixin(self, cleanup=None, preview=False):
        """cleanup 指定清理范围，preview 只统计；缺省执行例行维护。"""
        body = {} if cleanup is None else {"cleanup": cleanup, "preview": preview}
        return self._channel_value(self._request("POST", "/v1/facts/channels/weixin/maintenance", body))

    def weixin_status(self):
        """返回微信账本只读诊断。"""
        return self._channel_value(self._request("GET", "/v1/facts/channels/weixin/status"))

    def inbound_audit(self, hours, include_probe=False):
        """hours 为统计小时数，include_probe 控制是否附带断连证据。"""
        if not 0 < hours <= 24 * 365:
            raise ValueError("审计窗口须大于零且不超过一年")
        path = f"/v1/facts/channels/inbound-audit?hours={float(hours)}&probe={int(bool(include_probe))}"
        return self._channel_value(self._request("GET", path))

    def _channel_value(self, reply):
        """reply 为 Facts HTTP 回执，校验协议并提取通道事实。"""
        if reply.get("service") != "facts" or reply.get("protocol") != 1:
            raise RuntimeError("通道事实协议版本不匹配")
        value = reply.get("value")
        if not isinstance(value, dict):
            raise RuntimeError("通道事实格式无效")
        return value

    def _request(self, method, path, body=None):
        """method/path/body为请求要素；通信、鉴权和超时由公共传输负责，失败不回落其他地址。"""
        try:
            return decode_json(self.transport.request(method, path, encode_json(body)))
        except (OSError, ValueError) as error:
            raise RuntimeError("事实服务不可用：" + type(error).__name__)


_SHARED = {}


def facts_client(base_url=None, root=None):
    """base_url/root为可选覆盖；返回进程内共享客户端，避免每次请求都新建连接。"""
    key = (base_url or "default") + "|" + str(root or "")
    if key not in _SHARED:
        _SHARED[key] = FactsClient(base_url, root=root)
    return _SHARED[key]
