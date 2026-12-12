"""功能：迁移旧微信目录中的图谱回溯请求到记忆插件。
实现：显式读取一个旧请求，使用稳定操作号调用插件，成功后将旧文件改名留证。
注册参数：--marker 为旧请求文件绝对路径；--dry-run 只检查；项目根默认脚本上级。
"""

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pluginService.client.MemoryClient import MemoryClient  # noqa: E402


class MigrateGraphBackfill:
    """仅执行一次性旧请求迁移，不在服务运行时跨目录读取。"""

    def __init__(self, root=None):
        """root 为插件客户端所用项目根；默认脚本所在项目。"""
        self.root = Path(root or Path(__file__).resolve().parents[1])

    def run(self, marker, dry_run=False):
        """marker 为显式旧文件路径；dry_run 为只检查；返回迁移或检查摘要。"""
        path = Path(marker)
        if not path.is_absolute() or path.name != "graph-backfill.request" or path.is_symlink():
            raise ValueError("必须指定非符号链接的旧图谱请求绝对路径")
        raw = path.read_bytes()
        if len(raw) > 4096:
            raise ValueError("旧图谱请求文件过大")
        data = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(data, dict) or set(data) - {"days", "full_scan"}:
            raise ValueError("旧图谱请求格式无效")
        days = data.get("days", 30)
        full_scan = data.get("full_scan", False)
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 90 \
                or not isinstance(full_scan, bool):
            raise ValueError("旧图谱请求参数无效")
        digest = hashlib.sha256(os.fsencode(path) + b"\0" + raw).hexdigest()
        archived = path.with_name(path.name + ".migrated-" + digest[:12])
        if archived.exists():
            raise FileExistsError("迁移凭据已存在，请人工核查旧请求")
        result = {"days": days, "fullScan": full_scan, "archive": str(archived)}
        if dry_run:
            return {**result, "migrated": False}
        receipt = MemoryClient(self.root).admin("graph-backfill-migrate-" + digest,
            "graph-backfill-request", params={"days": days, "fullScan": full_scan})
        if not isinstance(receipt, dict) or not isinstance(receipt.get("id"), str):
            raise RuntimeError("记忆插件未返回有效回溯请求回执")
        if path.read_bytes() != raw:
            raise RuntimeError("旧请求在迁移期间被修改；保留原文件供人工核查")
        path.rename(archived)
        return {**result, "migrated": True, "requestId": receipt["id"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="迁移旧微信图谱回溯请求")
    parser.add_argument("--marker", required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    print(json.dumps(MigrateGraphBackfill().run(args.marker, args.dry_run), ensure_ascii=False))
