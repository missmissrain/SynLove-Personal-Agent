"""QQ 主动推送：把一条文本发给指定用户（QQ 官方机器人接口）。

职责：
- 用 config/secrets.json 里的 qq.appId/clientSecret 换 access_token（每次运行现换，2 小时有效期）；
- POST /v2/users/{openid}/messages，**不带 msg_id** → 走主动消息（不受"刚聊过"的窗口限制）；
- 主动消息失败且配置允许时，自动用 `is_wakeup=true` 再试一次（长期静默时的官方召回通道）；
- 返回结构化结果，供上层写库与日志。

注册参数（来自配置 push 段）：
    userOpenid         收件人 openid
    allowWakeupFallback 失败时是否用 is_wakeup 重试，默认 True
"""

import json
from pathlib import Path

from kernel.transport.HttpJson import JsonHttpClient, encode_json, path_segment

TOKEN_URL = "https://api.bot.qq.com/app/getAppAccessToken"
SEND_URL = "https://api.bot.qq.com/v2/users/{openid}/messages"
# 这些错误值得换 is_wakeup 再试（额度/权限/用户侧开关三类）
WAKEUP_RETRY_CODES = {40034100, 40034105, 304003, 304004}


class OfficialQqSender:
    """QQ 官方机器人主动消息发送器。"""

    def __init__(self, secrets_path, user_openid, allow_wakeup=True):
        """secrets_path：config/secrets.json；user_openid：收件人；allow_wakeup：失败是否用召回消息重试。"""
        self.secrets_path = Path(secrets_path)
        self.openid = user_openid
        self.allow_wakeup = bool(allow_wakeup)

    def _token(self):
        """无参数；换取 access_token，失败抛异常。"""
        return self.token_for(self.read_credentials())

    def read_credentials(self):
        """读取所属 QQ 配置，缺少文件时返回空对象。"""
        return (json.loads(self.secrets_path.read_text(encoding="utf-8-sig")).get("qq") or {}
                if self.secrets_path.is_file() else {})

    @staticmethod
    def token_for(qq):
        """qq 为机器人凭据；换取访问令牌。"""
        if not qq.get("appId") or not qq.get("clientSecret"):
            raise RuntimeError("secrets.json 缺 qq.appId / qq.clientSecret")
        data = JsonHttpClient(timeout=20, token=None).request_json(
            "POST", TOKEN_URL, {"appId": str(qq["appId"]), "clientSecret": str(qq["clientSecret"])})
        token = data.get("access_token")
        if not token:
            raise RuntimeError("QQ 响应缺少访问令牌")
        return token

    def bot_status(self):
        """无参数；仅返回官方机器人身份和加入链接。"""
        qq = self.read_credentials()
        if not (qq.get("appId") and qq.get("clientSecret")):
            return {"configured": False, "note": "还没填 AppID / AppSecret"}
        result = {"configured": True, "appId": str(qq["appId"])}
        try:
            token = self.token_for(qq)
            info = JsonHttpClient(timeout=10, token=None).request_json(
                "GET", "https://api.bot.qq.com/users/@me", headers={"Authorization": f"QQBot {token}"})
            result["bot"] = {key: info[key] for key in ("id", "username", "avatar", "share_url")
                             if isinstance(info.get(key), str)}
        except (ValueError, OSError, RuntimeError):
            result["error"] = "QQ 官方机器人状态暂不可用"
        return result

    def _send(self, token, content, wakeup=False):
        """发一条消息；wakeup=True 时带 is_wakeup，返回 (是否成功, 说明, 原始响应)。"""
        payload = {"content": content, "msg_type": 0}
        if wakeup:
            payload["is_wakeup"] = True
        try:
            status, raw = JsonHttpClient(timeout=30, token=None).request_response(
                "POST", SEND_URL.format(openid=path_segment(self.openid)), encode_json(payload),
                accept_errors=True, headers={"Authorization": f"QQBot {token}"})
            if status >= 400:
                body = raw[:4096].decode("utf-8", errors="replace")
                try:
                    data = json.loads(body or "{}")
                except json.JSONDecodeError:
                    data = {"raw": body}
                return False, f"HTTP {status}：{data.get('message') or data.get('raw', '')}", data
            data = json.loads(raw)
            ok = bool(data.get("id"))
            return ok, ("已发送" if ok else "接口未返回消息 id"), data
        except OSError as error:
            return False, f"网络错误：{error}", {}

    def push(self, content):
        """发送文本，返回 dict(ok, mode, detail)；主动消息失败会按配置回落 is_wakeup。"""
        token = self._token()
        ok, detail, data = self._send(token, content)
        print(f"[推送] 主动消息：{'成功' if ok else '失败'}（{detail}）", flush=True)
        if ok:
            return {"ok": True, "mode": "active", "detail": detail, "state": "delivered", "id": data["id"]}
        code = data.get("code")
        if not (self.allow_wakeup and (code in WAKEUP_RETRY_CODES or code is None)):
            return {"ok": False, "mode": "active", "detail": f"{detail}（code={code}）"}
        print("[推送] 主动消息被拒，改用 is_wakeup 召回消息重试 …", flush=True)
        ok2, detail2, data2 = self._send(token, content, wakeup=True)
        print(f"[推送] 召回消息：{'成功' if ok2 else '失败'}（{detail2}）", flush=True)
        return {
            "ok": bool(ok2),
            "mode": "wakeup" if ok2 else "wakeup_failed",
            "detail": f"{detail2}（code={data2.get('code')}）" if not ok2 else detail2,
            **({"state": "delivered", "id": data2["id"]} if ok2 else {}),
        }
