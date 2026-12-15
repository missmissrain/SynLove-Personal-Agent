"""功能：在指定隔离测试根验证源码版本回退、旧宿主启动和当前版本恢复。
实现：完整摘要预检，历史备份按原字节重建差异；任何旧版失败均恢复当前源码，再验证新宿主。
注册参数：root必须是refactor-acceptance-*；before/after为完整源码清单，history为隔离根内备份目录。
仅覆盖清单声明的四仓源码，不回滚业务数据库、私有配置、依赖或生产目录。
"""
import argparse
import hashlib
import json
import os
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessSpec import ProcessSpec
from kernel.storage.AtomicJson import AtomicJson


class SourceRollbackAcceptance:
    """拥有单轮差异快照、恢复顺序和两次真实宿主的验收器。"""

    REPOS = {'personal-agent', 'backend-service', 'terminal-pc', 'relay'}

    def __init__(self, root, before, after, history):
        """root为隔离父根，before/after为清单路径，history为旧源码备份目录列表。"""
        self.root = Path(root).resolve()
        if not self.root.name.startswith('refactor-acceptance-'):
            raise ValueError('只允许隔离验收根')
        self.history = [self._inside(Path(path)) for path in history]
        self.before = self._manifest(before)
        self.after = self._manifest(after)
        self.out = self.root / 'SourceRollbackAcceptance' / uuid.uuid4().hex
        self.out.mkdir(parents=True, exist_ok=False)
        self.manager = ProcessManager(self.root / 'personal-agent', self.out)

    def _inside(self, path):
        """path为已有或拟写文件；解析链接后必须仍位于明确隔离根内。"""
        path = path.resolve()
        if not path.is_relative_to(self.root):
            raise ValueError('回退路径越出隔离根')
        return path

    def _target(self, name):
        """name为清单中的仓库相对路径；拒绝绝对路径、父级跳转和非源码仓库。"""
        path = Path(name)
        if path.is_absolute() or '..' in path.parts or not path.parts or path.parts[0] not in self.REPOS:
            raise ValueError('源码清单路径无效')
        return self._inside(self.root / path)

    def _manifest(self, path):
        """path为隔离根内完整清单；校验唯一文件名、删除项和SHA256格式。"""
        value = json.loads(self._inside(Path(path)).read_text(encoding='utf-8-sig'))
        files = {}
        for row in value['files']:
            name, digest = row['path'], row['sha256']
            self._target(name)
            if name in files or not isinstance(digest, str) or len(digest) != 64:
                raise ValueError('源码摘要或重复条目无效')
            int(digest, 16)
            files[name] = digest
        deleted = value.get('deleted', [])
        for name in deleted:
            self._target(name)
            if name in files:
                raise ValueError('清单同时声明存在和删除')
        return {'files': files, 'deleted': deleted}

    @staticmethod
    def _digest(path):
        """path为源码文件；存在时计算SHA256，否则返回None。"""
        return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None

    def _verify(self, manifest):
        """manifest为目标完整清单；同时验证全部文件摘要与声明退役路径。"""
        bad = [name for name, digest in manifest['files'].items() if self._digest(self._target(name)) != digest]
        bad += [name for name in manifest['deleted'] if self._target(name).exists()]
        if bad:
            raise ValueError('完整源码摘要不符：' + ', '.join(bad[:3]))

    def _prepare(self):
        """无参数；任何修改前验证当前完整版本，并把两版本差异的原字节保存到独占目录。"""
        self._verify(self.after)
        plan = []
        for name in sorted(set(self.before['files']) | set(self.after['files'])):
            old, new = self.before['files'].get(name), self.after['files'].get(name)
            if old == new:
                continue
            slot = str(len(plan))
            for label, digest in (('before', old), ('after', new)):
                if digest is None:
                    continue
                candidates = [self._target(name)] + [self._inside(folder / name) for folder in self.history]
                source = next((path for path in candidates if self._digest(path) == digest), None)
                if source is None:
                    raise ValueError('缺少原字节，禁止回退：' + name)
                target = self.out / label / slot
                target.parent.mkdir(parents=True, exist_ok=True)
                AtomicJson.write_bytes(target, source.read_bytes())
            plan.append({'path': name, 'slot': slot, 'before': old, 'after': new})
        AtomicJson.write(self.out / '恢复计划.json', plan)
        return plan

    def _apply(self, plan, label):
        """plan为预检完成的差异，label为before/after；只原子替换所属清单文件。"""
        for row in plan:
            target = self._target(row['path'])
            if row[label] is None:
                target.unlink(missing_ok=True)
            else:
                saved = self.out / label / row['slot']
                if self._digest(saved) != row[label]:
                    raise ValueError('恢复快照损坏')
                target.parent.mkdir(parents=True, exist_ok=True)
                AtomicJson.write_bytes(target, saved.read_bytes())

    def _run_host(self, label):
        """label为源码版本；启动该版本真实CLI，要求健康、Facts依赖恢复及进程端口全部回收。"""
        # 旧版夹具固定状态目录；保留其旧产物，让旧版本也使用全新身份而不放宽配对保护。
        legacy = self._inside(self.root / 'StackCoreHostAcceptance20261213-0920')
        if legacy.exists():
            legacy.rename(self.out / ('旧固定宿主产物-' + label))
        repo = self.root / 'personal-agent'
        log = self.out / (label + '.log')
        child = self.manager.spawn(ProcessSpec(label,
            [sys.executable, '-X', 'utf8', str(repo / 'tools/acceptance/StackHostAcceptance.py'), '--root', str(repo)],
            cwd=repo, env=dict(os.environ), log_path=log))
        deadline = time.monotonic() + 180
        while child.poll() is None and time.monotonic() < deadline:
            time.sleep(.2)
        if child.poll() is None:
            self.manager.stop(label, tree=True)
            raise TimeoutError('版本宿主验收超时')
        values = []
        for line in log.read_text(encoding='utf-8', errors='replace').splitlines():
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict) and 'portsReleased' in value:
                values.append(value)
        if child.returncode or len(values) != 1:
            raise RuntimeError('版本宿主验收失败：' + label)
        value = values[0]
        dependency = value.get('terminalFactsDependency', {})
        if not (value.get('ok') and value.get('portsReleased') and value.get('samples') == 4
                and all(value.get('stopped', {}).values()) and dependency.get('factsDownNewCommand') == 503
                and dependency.get('factsDownPriorIdRecovered') and dependency.get('factsRestartProbeExecuted')):
            raise RuntimeError('版本宿主闭环或回收不完整')
        return value

    def run_acceptance(self):
        """无参数；回退旧源码并真实启动，始终恢复当前原字节，最后再启动当前版本。"""
        result = {'ok': False, 'scope': 'source_version_rollback', 'businessDataRollback': 'not_tested',
                  'artifactRoot': str(self.out), 'restoredCurrent': False}
        try:
            try:
                plan = self._prepare()
            except Exception as error:
                result['preflightError'] = {'type': type(error).__name__, 'message': str(error)}
                raise
            try:
                self._apply(plan, 'before')
                self._verify(self.before)
                result['beforeFiles'] = len(self.before['files'])
                result['before'] = self._run_host('before')
            except Exception as error:
                result['beforeError'] = {'type': type(error).__name__, 'message': str(error)}
                raise
            finally:
                try:
                    self._apply(plan, 'after')
                    self._verify(self.after)
                    result['restoredCurrent'] = True
                    result['afterFiles'] = len(self.after['files'])
                    result['changedFiles'] = len(plan)
                    result['after'] = self._run_host('after')
                    self._verify(self.after)
                except Exception as error:
                    result['afterError'] = {'type': type(error).__name__, 'message': str(error)}
                    raise
            result['ok'] = True
            return result
        finally:
            AtomicJson.write(self.out / '源码版本回退验收.json', result)
            print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', required=True)
    parser.add_argument('--before-manifest', required=True)
    parser.add_argument('--after-manifest', required=True)
    parser.add_argument('--history', nargs='+', required=True)
    args = parser.parse_args()
    SourceRollbackAcceptance(args.root, args.before_manifest, args.after_manifest, args.history).run_acceptance()
