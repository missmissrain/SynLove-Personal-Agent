"""功能：读取记忆服务的 JSONL 文件并原子替换。注册参数：无。"""

import json


class JsonLines:
    """为时间线与图谱提供相同的 JSONL 文件操作。"""

    @staticmethod
    def read(path):
        """path 为受信任的服务文件路径；读取合法 JSONL，忽略损坏行以保证查询可用。"""
        if not path.exists():
            return []
        result = []
        try:
            with path.open("rb") as handle:
                for line in handle:
                    try:
                        value = json.loads(line.decode("utf-8"))
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        continue
                    if isinstance(value, dict):
                        result.append(value)
        except OSError:
            return []
        return result

    @staticmethod
    def write(path, rows):
        """path 为服务目录内的 JSONL 文件；原子替换完整内容。"""
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text("".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
                                      for row in rows), encoding="utf-8")
        temporary.replace(path)
