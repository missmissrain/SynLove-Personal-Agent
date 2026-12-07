"""功能：主动服务统一拥有自迭代设置，GUI仅提交字段和值。
实现：同一声明生成控件和校验白名单；时间写Scheduler，其他字段保留原维护配置。
注册参数：root为部署根，scheduler为当前宿主执行器；不会创建或启用未登记任务。
"""
import json
import threading
from pathlib import Path


class IterationSettings:
    """配置读写和字段校验的唯一业务入口。"""

    def __init__(self, root, scheduler):
        """root指定维护配置位置；scheduler可为空，此时不提供时间控件。"""
        self.path = Path(root) / 'config/nightlyMaintenance.json'
        self.scheduler = scheduler
        self.lock = threading.RLock()
        self.schema = json.loads(Path(__file__).with_name('SettingsSchema.json').read_text('utf-8'))

    def controls(self):
        """无参数；只返回白名单控件，不暴露仓库路径、命令、凭据或原始配置。"""
        with self.lock:
            data = json.loads(self.path.read_text('utf-8-sig')) if self.path.exists() else {}
            if not isinstance(data, dict) or not isinstance(data.get('execution', {}), dict):
                raise ValueError('维护配置格式无效')
            rows = []
            for field in self.schema:
                section = data.get(field['section'], {}) if field.get('section') else data
                value = section.get(field['key'], field['default'])
                if field.get('job'):
                    job = self.scheduler.registry.get(field['job']) if self.scheduler else None
                    if not job or job['schedule'].get('type') != 'daily':
                        continue
                    value = job['schedule'].get('at') or '03:00'
                options = list(field.get('options', []))
                if field.get('job') and value not in [row['value'] for row in options]:
                    options.append({'value': value, 'label': value})
                rows.append({'key': 'iteration.' + field['key'], 'label': field['label'],
                             'kind': field['kind'], 'value': value,
                             'options': options, 'help': '下一轮任务生效'})
            return rows

    def save(self, key, value):
        """key/value为白名单字段及界面文本；原子写入成功才返回确认，非法值不触碰文件。"""
        field = next((row for row in self.schema if row['key'] == key), None)
        if field is None or not isinstance(value, str):
            raise ValueError('未知设置或值类型无效')
        allowed = {'true': True, 'false': False, '1': True, '0': False} if field['kind'] == 'bool' else {
            str(row['value']): row['value'] for row in field['options']}
        if not field.get('job') and value not in allowed:
            raise ValueError('设置值不在白名单')
        with self.lock:
            if field.get('job'):
                if self.scheduler is None:
                    raise KeyError('未配置主动任务')
                self.scheduler.set_daily(field['job'], value)
            else:
                data = json.loads(self.path.read_text('utf-8-sig')) if self.path.exists() else {}
                if not isinstance(data, dict) or not isinstance(data.get('execution', {}), dict):
                    raise ValueError('维护配置格式无效')
                target = data.setdefault(field['section'], {}) if field.get('section') else data
                target[key] = allowed[value]
                self.path.parent.mkdir(parents=True, exist_ok=True)
                if self.path.exists():
                    self.path.with_suffix('.json.bak').write_bytes(self.path.read_bytes())
                temp = self.path.with_suffix('.tmp')
                temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
                temp.replace(self.path)
        return {'ok': True, 'note': '自迭代设置已保存，下一轮生效'}
