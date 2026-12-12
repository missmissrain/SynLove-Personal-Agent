"""功能：将 Facts 观测中继凭据从旧共享模型配置迁入 Facts 私有目录。
实现：先预览环境名，应用时备份两端并原子写入；冲突拒绝覆盖，失败恢复。
注册参数：--root 为项目根，默认当前主仓；--apply 才写盘，默认仅预览。
"""

import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kernel.storage.AtomicJson import AtomicJson


class ObservationSecretMigration:
    """离线迁移 Facts 观测凭据，不在报告中显示密钥正文。"""

    def __init__(self, root):
        """root 为项目根；只定位固定的旧模型文件和 Facts 私有文件。"""
        self.root = Path(root).resolve()
        self.config = self.root / "config"
        self.old_secrets = self.config / "secrets.json"
        self.observation = self.config / "observationConfig.json"
        self.target = self.config / "facts" / "ObservationSecrets.json"
        self.backup = self.root / "备份" / "ObservationSecretMigrationv1.0"

    @staticmethod
    def _read(path):
        """path 为 JSON 文件；文件缺失返回空对象，损坏显式失败。"""
        if not path.is_file():
            return {}
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(value, dict):
            raise ValueError("凭据配置必须是 JSON 对象")
        return value

    def _plan(self):
        """无参数；只找旧中继令牌，不复制 Models 所拥有的 provider 凭据。"""
        secrets = self._read(self.old_secrets)
        observation = self._read(self.observation)
        target = self._read(self.target)
        result = {}
        relay = observation.get("relay") or {}
        env_name = relay.get("apiKeyEnv", "RELAY_TOKEN")
        if not isinstance(env_name, str) or not env_name:
            raise ValueError("观测凭据环境名无效")
        token = (secrets.get("relay") or {}).get("token")
        if env_name == "RELAY_TOKEN" and isinstance(token, str) and token:
            result["RELAY_TOKEN"] = token
        for name, value in result.items():
            if name in target and target[name] != value:
                raise ValueError("Facts 私有凭据与旧值冲突")
        return secrets, target, result

    def preview(self):
        """无参数；只报告待迁环境名及冲突，不输出令牌。"""
        _, _, result = self._plan()
        return {"target": str(self.target), "keys": sorted(result), "ready": bool(result)}

    def apply(self):
        """无参数；停服后备份、写入私有凭据并清除旧 relay.token。"""
        secrets, target, result = self._plan()
        if not result:
            raise ValueError("没有可迁移的观测凭据")
        if self.backup.exists():
            raise FileExistsError("迁移备份已存在，请先核对上次执行结果")
        self.backup.mkdir(parents=True)
        originals = {}
        for path in (self.old_secrets, self.target):
            originals[path] = path.read_bytes() if path.is_file() else None
            if originals[path] is not None:
                shutil.copy2(path, self.backup / ("旧共享密钥.json" if path == self.old_secrets else "Facts私有密钥.json"))
        (self.backup / "备份记录.json").write_text(json.dumps({
            "version": "1.0", "source": str(self.old_secrets), "target": str(self.target),
            "keys": sorted(result)}, ensure_ascii=False, indent=2), encoding="utf-8")
        (self.backup / "版本说明.md").write_text(
            "# Facts 观测凭据迁移备份 v1.0\n\n包含私密配置原件，恢复前先停止 Facts 服务。\n",
            encoding="utf-8")
        try:
            self.target.parent.mkdir(parents=True, exist_ok=True)
            AtomicJson.write(self.target, {**target, **result})
            if any(self._read(self.target).get(name) != value for name, value in result.items()):
                raise RuntimeError("Facts 私有观测凭据回读失败")
            if ("RELAY_TOKEN" in result and self.old_secrets.is_file()
                    and isinstance(secrets.get("relay"), dict)):
                secrets["relay"].pop("token", None)
                if not secrets["relay"]:
                    secrets.pop("relay")
                AtomicJson.write(self.old_secrets, secrets)
        except Exception:
            for path, body in originals.items():
                if body is None:
                    if path.exists():
                        path.unlink()
                else:
                    path.write_bytes(body)
            raise
        return {"migrated": True, "keys": sorted(result), "backup": str(self.backup)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="离线迁移 Facts 观测凭据")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    migration = ObservationSecretMigration(args.root)
    print(json.dumps(migration.apply() if args.apply else migration.preview(), ensure_ascii=False))
