"""功能：自迭代任务登记表。每个任务只描述「做什么」，不负责调度与执行。

注册参数 path 为 config/iteration.json；默认包含预演、技能沉淀、夜间维护与日记归档。
任务字段：name、description、command（数组）、schedule（daily/interval/manual）、timeout、enabled。
"""

import json
from pathlib import Path


class JobRegistry:
    """读取与校验自迭代任务。"""

    def __init__(self, path):
        """path 为 iteration.json 路径。"""
        self.path = Path(path)
        self.source = self.path.read_text('utf-8-sig') if self.path.is_file() else '{}'
        data = json.loads(self.source)
        self.jobs = {}
        for item in data.get("jobs") or []:
            name = str(item.get("name") or "").strip()
            command = item.get("command")
            if not name or not isinstance(command, list) or not command:
                continue
            self.jobs[name] = {
                "name": name,
                "description": str(item.get("description") or ""),
                "command": [str(part).replace("{python}", __import__("sys").executable)
                            .replace("{root}", str(self.path.parents[1]))
                            for part in command],
                "schedule": dict(item.get("schedule") or {"type": "manual"}),
                "timeout": int(item.get("timeout") or 3600),
                "retries": max(0, int(item.get("retries") or 0)),
                "retryMinutes": max(1, int(item.get("retryMinutes") or 30)),
                "enabled": bool(item.get("enabled", True)),
            }

    def list(self):
        """无参数；返回全部任务（按名称排序）。"""
        return [self.jobs[name] for name in sorted(self.jobs)]

    def get(self, name):
        """name 为任务名；返回任务或 None。"""
        return self.jobs.get(str(name))

    def set_daily(self, name, at):
        """name/at为已登记任务及每日时间；保留其他原始字段，原子落盘后更新内存。"""
        if name not in self.jobs:
            raise KeyError('未登记的任务：' + name)
        if self.path.read_text('utf-8-sig') != self.source:
            raise RuntimeError('任务配置已在服务外修改，需重新加载后再设置')
        data = json.loads(self.source)
        row = next(item for item in data['jobs'] if item.get('name') == name)
        row['schedule'] = {**row.get('schedule', {}), 'type': 'daily', 'at': at}
        self.path.with_suffix('.json.bak').write_bytes(self.path.read_bytes())
        temp = self.path.with_suffix('.tmp')
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        source = temp.read_text('utf-8')
        temp.replace(self.path)
        self.source = source
        self.jobs[name] = {**self.jobs[name], 'schedule': dict(row['schedule'])}
