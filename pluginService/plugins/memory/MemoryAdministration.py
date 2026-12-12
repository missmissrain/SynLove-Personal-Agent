"""功能：记忆所属服务的统计与显式清空，不向模型工具清单开放。
实现：仅处理仓储固定文件名，先校验全部目标；禁止符号链接与客户端路径，清空图谱后重建中心。
注册参数：timeline/graph为所属仓储；操作由鉴权管理接口经串行Worker调用。
"""
import re
from pluginService.plugins.memory.GraphBackfill import GraphBackfill


class MemoryAdministration:
    """只操作记忆仓储拥有的已知文件，不递归删除目录或未知用户文件。"""

    def __init__(self, timeline, graph):
        """timeline/graph为已解析服务配置的仓储，不接受请求中的路径覆盖。"""
        self.timeline, self.graph = timeline, graph

    def handle(self, body):
        """body 含统计、清空或图谱回溯动作；只访问记忆所属存储。"""
        if isinstance(body, dict) and body.get('action') == 'summary-state':
            if set(body) - {'action', 'date', 'failed'}:
                raise ValueError('摘要状态参数无效')
            return {'failures': self.timeline.summary_state(body.get('date'), body.get('failed'))}
        if isinstance(body, dict) and body.get('action') in (
                'graph-backfill-request', 'graph-backfill-status', 'graph-backfill-ack'):
            action = body['action']
            backfill = GraphBackfill(self.graph.directory)
            if action == 'graph-backfill-request':
                if set(body) - {'action', 'days', 'fullScan'}:
                    raise ValueError('图谱回溯请求参数无效')
                return backfill.request(body.get('days', 30), body.get('fullScan', False))
            if action == 'graph-backfill-status':
                if set(body) != {'action'}:
                    raise ValueError('图谱回溯状态参数无效')
                return {'request': backfill.pending()}
            if set(body) != {'action', 'id'} or not isinstance(body['id'], str):
                raise ValueError('图谱回溯确认参数无效')
            return {'acknowledged': backfill.acknowledge(body['id'])}
        if not isinstance(body, dict) or set(body) - {'action', 'target'}:
            raise ValueError('记忆管理参数无效')
        action = body.get('action')
        if action in ('stats', 'overview') and set(body) == {'action'}:
            days, offset = [], 0
            while True:
                page = self.timeline.days(100, offset)
                days.extend(page)
                if len(page) < 100:
                    break
                offset += len(page)
            graph = self.graph.snapshot()
            if action == 'overview':
                return {'timeline_days': len(days), 'last_day': days[0]['date'] if days else None,
                        'graph': len(graph['nodes']),
                        'timeline_updated_at': max((row['updated_at'] for row in days), default=None),
                        'graph_updated_at': max((row['updated_at'] for row in graph['nodes'] + graph['edges']
                                                 if isinstance(row.get('updated_at'), (int, float))), default=None)}
            return {'timeline': {'days': len(days), 'entries': sum(day['entries'] for day in days),
                    'bytes': sum(path.stat().st_size for path in self._files('timeline')), 'dir': 'remote'},
                    'graph': {'people': len(graph['nodes']), 'relations': len(graph['edges']),
                    'bytes': sum(path.stat().st_size for path in self._files('graph')), 'dir': 'remote'}}
        target = body.get('target')
        if action != 'clear' or target not in ('timeline', 'graph'):
            raise ValueError('记忆管理动作无效')
        files = self._files(target)
        size = sum(path.stat().st_size for path in files)
        for path in files:
            path.unlink()
        if target == 'graph':
            self.graph.ensure_center()
        return {'target': target, 'files': len(files), 'bytes': size, 'dir': 'remote'}

    def _files(self, target):
        """target为仓储标识；返回已知权威/派生文件，遇到链接或同名目录时先拒绝整次操作。"""
        root = (self.timeline if target == 'timeline' else self.graph).directory
        if root.exists() and not root.is_dir():
            raise ValueError('记忆仓储必须为目录')
        names = ('index.json', 'summaryFailures.json') if target == 'timeline' else (
            'nodes.jsonl', 'edges.jsonl', 'index.json', 'watermark.json', 'graph.md', 'backfillRequest.json')
        files = [root / name for name in names]
        if target == 'timeline':
            days = root / 'days'
            if days.is_symlink():
                raise ValueError('记忆目录不接受符号链接')
            if days.exists():
                files.extend(path for path in days.iterdir() if re.fullmatch(
                    r'\d{4}-\d{2}-\d{2}\.(?:jsonl|md|summary\.md|summary\.json|summary\.meta\.json)', path.name))
        if any(path.is_symlink() or path.exists() and not path.is_file() for path in files):
            raise ValueError('记忆文件类型无效')
        return [path for path in files if path.is_file()]
