"""主进程与工具使用的终端管理客户端：从私有配置加载本机服务器API，不持有终端私钥。

注册参数config为文件路径或已加载对象；必须显式提供adminURL与adminToken，不自动重试写请求。
"""
import json
import time
import urllib.error
import uuid
from pathlib import Path

from kernel.transport.HttpJson import JsonHttpClient


class TerminalApiClient:
    """将模型工具和GUI统一连接至设备状态的唯一来源。"""

    def __init__(self, config):
        """config为管理员配置或桥接配置，含adminURL与adminToken。"""
        self.config=json.loads(Path(config).read_text(encoding="utf-8-sig")) if not isinstance(config,dict) else config
        if not isinstance(self.config.get("adminURL"), str) or not self.config["adminURL"].strip():
            raise ValueError("终端管理地址未配置")
        if not isinstance(self.config.get("adminToken"), str) or not self.config["adminToken"]:
            raise ValueError("终端管理令牌未配置")

    def request_json(self,method,path,data=None,timeout=8,*,require_ok=True):
        """method/path/data 为 API 与正文，timeout 为秒数，require_ok 控制是否拒绝业务失败回执。"""
        limit = 86400 if path == "/v1/artifacts" else 310 if path == "/v1/audio/route" else 8
        response_limit = 4 * 1024 * 1024 if path == "/v1/artifacts" else 1024 * 1024
        return JsonHttpClient(base=self.config["adminURL"],
                              token=self.config["adminToken"], limit=response_limit,
                              timeout=max(.001, min(limit, timeout)), require_ok=require_ok,
                              error_message="终端管理拒绝请求").request_json(method, path, data)

    def execute_command(self,device,command,wait_seconds=35):
        """device为设备ID，command为类型化指令；同一ID的提交最多重试一次，超时保留该ID供后查。"""
        deadline=time.monotonic()+wait_seconds
        key = command.get("id") or uuid.uuid4().hex
        body={"deviceId":device,"command":{**command,"id":key}}
        posted=False
        for attempt in range(2):
            try:
                self.request_json("POST","/v1/commands",body,
                                  timeout=max(.001, deadline-time.monotonic()))
                posted=True
                break
            except urllib.error.HTTPError:
                raise
            except (OSError, TimeoutError):
                if attempt == 1 or time.monotonic() >= deadline:
                    break
        if not posted:
            return {"ok":False,"pending":True,"requestId":key,"error":"提交回执未确认，请按请求ID查询，不要重复执行"}
        while time.monotonic()<deadline:
            try:
                value=self.request_json("GET","/v1/commands/"+key,timeout=deadline-time.monotonic())
            except urllib.error.HTTPError:
                raise
            except (OSError, TimeoutError):
                break
            if value["state"]=="done":
                return value["result"]
            time.sleep(min(.15, max(0, deadline-time.monotonic())))
        return {"ok":False,"pending":True,"requestId":key,"error":"指令已提交，尚未确认完成；不要重复执行"}

    def execute_commands(self, device, commands, wait_seconds=35):
        """device为同一设备，commands最多8个有序文件操作；先依序入队再等回执，超时不重放。"""
        if not isinstance(commands, list) or not 1 <= len(commands) <= 8:
            raise ValueError("文件流水线批次须为1至8项")
        if any(item.get("type") != "file" for item in commands):
            raise ValueError("批量流水线只允许文件操作")
        deadline = time.monotonic() + wait_seconds
        keys = []
        for command in commands:
            if time.monotonic() >= deadline:
                raise TimeoutError("文件批次入队超时；已提交请求编号：" + ",".join(keys))
            key = command.get("id") or uuid.uuid4().hex
            keys.append(key)
            body={"deviceId": device, "command": {**command, "id": key}}
            posted=False
            for attempt in range(2):
                try:
                    self.request_json("POST", "/v1/commands", body,
                                      timeout=max(.001, deadline-time.monotonic()))
                    posted=True
                    break
                except urllib.error.HTTPError:
                    raise
                except (OSError, TimeoutError) as exc:
                    if attempt == 1 or time.monotonic() >= deadline:
                        raise OSError("文件入队回执未确认；不要重放；请求编号：" + ",".join(keys)) from exc
        replies = {}
        while time.monotonic() < deadline:
            for key in keys:
                if key in replies:
                    continue
                if time.monotonic() >= deadline:
                    break
                try:
                    value = self.request_json("GET", "/v1/commands/" + key,
                                              timeout=deadline-time.monotonic())
                except urllib.error.HTTPError:
                    raise
                except (OSError, TimeoutError):
                    continue
                if value["state"] == "done":
                    replies[key] = value["result"]
            if len(replies) == len(keys):
                return [replies[key] for key in keys]
            time.sleep(min(.15, max(0, deadline-time.monotonic())))
        return [replies.get(key, {"ok": False, "pending": True, "requestId": key,
                "error": "文件块待确认；不要重复提交"}) for key in keys]
