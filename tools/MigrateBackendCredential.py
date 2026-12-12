"""功能：把旧控制台后台密钥迁到 Models 服务所有的凭据库。
实现：默认只报告有无密钥；--apply 经本机 ModelHub 写入并回读校验后备份旧文件、删除旧字段。
注册参数：--root 为主项目根，--apply 默认关闭；输出只含状态，不输出密钥。
"""

import argparse
import json
from pathlib import Path
import shutil
from datetime import datetime, timezone

from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.storage.AtomicJson import AtomicJson
from kernel.transport.HttpJson import JsonHttpClient, split_url


class MigrateBackendCredential:
    """原密钥经本机服务协议迁移，其他私人配置字段原样保留。"""

    def __init__(self, root):
        """root 为主项目根；运行时只允许回环 ModelHub。"""
        self.root = Path(root).resolve()

    def migrate(self, apply=False):
        """apply 为真才迁移；返回不含密钥的迁移状态。"""
        path = self.root / "config/secrets.json"
        data = json.loads(path.read_text("utf-8-sig")) if path.is_file() else {}
        if not isinstance(data, dict):
            raise ValueError("旧凭据配置必须为对象")
        section = data.get("backendService") or {}
        if not isinstance(section, dict):
            raise ValueError("旧后台凭据配置必须为对象")
        key = section.get("apiKey") or ""
        result = {"found": bool(key), "applied": False, "backup": None}
        if not apply or not key:
            return result
        if not isinstance(key, str):
            raise ValueError("后台密钥格式无效")
        cfg = ServiceCatalog(root=self.root).get_service("modelhub")
        url = split_url(cfg["baseURL"])
        if url.scheme != "http" or url.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("密钥迁移只允许本机 ModelHub")
        client = JsonHttpClient(cfg["baseURL"], timeout=8, limit=8192)
        target = "/v1/config/backend-credential"
        previous = client.request_json("GET", target)
        if previous.get("ok") is not True:
            raise RuntimeError("Models 凭据接口不可用")
        if previous.get("hasApiKey") and previous.get("apiKey") != key:
            raise RuntimeError("Models 已保存另一把密钥，拒绝覆盖")
        if not previous.get("hasApiKey"):
            saved = client.request_json("POST", target, {"apiKey": key})
            if saved.get("ok") is not True:
                raise RuntimeError("Models 拒绝密钥迁移")
        current = client.request_json("GET", target)
        if current.get("apiKey") != key:
            raise RuntimeError("Models 密钥回读不一致，保留旧文件")
        backup = path.with_name(path.name + ".beforeModelMigration." +
                                datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f") + ".bak")
        shutil.copy2(path, backup)
        section.pop("apiKey", None)
        if section:
            data["backendService"] = section
        else:
            data.pop("backendService", None)
        AtomicJson.write(path, data)
        result.update(applied=True, backup=str(backup))
        return result

    @staticmethod
    def run():
        """无参数；解析命令行并仅打印脱敏状态。"""
        parser = argparse.ArgumentParser()
        parser.add_argument("--root", required=True)
        parser.add_argument("--apply", action="store_true")
        args = parser.parse_args()
        print(json.dumps(MigrateBackendCredential(args.root).migrate(args.apply), ensure_ascii=False))


if __name__ == "__main__":
    MigrateBackendCredential.run()
