"""功能：QQ主动投递与机器人身份的Python适配器，不再实现平台HTTP或换取令牌。
实现：调用Channels唯一协议进程；凭据、令牌缓存与召回策略由同一QqPlatform持有。
注册参数：root为所属服务根，user_openid为收件人，allow_wakeup为显式召回开关。
"""
import uuid
from pathlib import Path

from channels.QqCredentials import QqCredentials
from channels.connectors.ConnectorProcess import ConnectorProcess


class OfficialQqSender:
    """通道服务内部Python到平台协议进程的薄适配器。"""

    def __init__(self, root, user_openid, allow_wakeup=True):
        """root/user_openid为服务根及用户标识；allow_wakeup必须为布尔值，不猜测发送目标。"""
        if type(allow_wakeup) is not bool:
            raise ValueError("QQ召回开关必须为布尔值")
        self.root = Path(root)
        self.openid = str(user_openid)
        self.allow_wakeup = allow_wakeup

    def _call(self, action, args):
        """action/args为固定平台能力；失败只返回协议错误类型，不回显凭据。"""
        reply = ConnectorProcess.for_root(self.root).call(action, args, uuid.uuid4().hex)
        if not reply.get("ok") or not isinstance(reply.get("value"), dict):
            raise RuntimeError("QQ协议调用失败：" + str(reply.get("errorType") or "InvalidReply"))
        return reply["value"]

    def bot_status(self):
        """无参数；未配置返回明确状态，已配置身份经唯一令牌缓存查询公开字段。"""
        if not QqCredentials(self.root).read():
            return {"configured": False, "note": "还没填AppID / AppSecret"}
        return self._call("qq.bot_status", {})

    def push(self, content):
        """content为主动消息正文；只执行一次协议请求，平台确定性拒绝的召回由所属进程处理。"""
        if not isinstance(content, str) or not content.strip() or not self.openid:
            raise ValueError("QQ投递缺少正文或接收人")
        return self._call("qq.send_official", {"text": content, "target": {"userOpenid": self.openid},
                                               "allowWakeup": self.allow_wakeup})
