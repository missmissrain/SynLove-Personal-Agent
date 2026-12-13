"""原子保存 JSON。路径由所属仓储提供，临时文件与目标文件位于同一目录。"""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


class AtomicJson:
    """统一文件替换和失败清理，调用方负责目标目录与并发更新语义。"""

    @staticmethod
    def write(path, value):
        """path 为目标文件，value 为待保存对象。刷新内容后原子替换。"""
        AtomicJson.write_bytes(path, json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8"))

    @staticmethod
    def write_bytes(path, data):
        """path 为所属仓储目标，data 为原始字节；保留 BOM/换行以支持精确回滚。"""
        target = Path(path)
        temporary = None
        try:
            with NamedTemporaryFile(mode="wb", dir=target.parent,
                                    prefix=f".{target.stem}-", suffix=".tmp", delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
