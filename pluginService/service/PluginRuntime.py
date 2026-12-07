"""功能：迁移期四业务端点的唯一装配入口，复用公共宿主/HTTP，不复制业务或队列实现。
实现：显式分离规范源码与数据根，注入所属路径、依赖健康和旧浏览器默认值。
注册参数：service为reminders/digest/video/crawler，--data-root与--config必填，host默认回环。
"""
import argparse
import importlib.util
import os
import signal
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from kernel.registry.ServiceCatalog import ServiceCatalog
from microServices.ServiceHost import ServiceHost
from microServices.LegacyReminderSettings import LegacyReminderSettings
from pluginService.service.PluginReadiness import PluginReadiness


class PluginRuntime:
    """只装配迁移期插件端点；不接管Core/Facts等其他服务角色。"""

    SERVICES = ('reminders', 'digest', 'video', 'crawler')

    @staticmethod
    def create_host(name, registry, root):
        """name/registry为业务与配置，root为所属数据根；返回绑定规范Worker的公共宿主。"""
        if name not in PluginRuntime.SERVICES:
            raise ValueError('未知插件端点')
        if importlib.util.find_spec('jsonschema') is None:
            raise RuntimeError('规范插件Worker缺少jsonschema，请配置共享依赖环境后启动')
        root = Path(root).resolve()
        if (root / 'runtime/migrationInProgress.json').exists():
            raise RuntimeError('数据导入未完成，拒绝启动')
        cfg, env = registry.get_service(name), {}
        if name in ('reminders', 'digest'):
            prefix = 'SYNLOVE_' + name.upper()
            env[prefix + '_DB'] = str((root / (cfg.get('databasePath') or os.environ.get(prefix + '_DB')
                or ('runtime/reminders.db' if name == 'reminders' else 'runtime/newsDigest.db'))).resolve())
            env[prefix + '_CONFIG'] = str((root / (cfg.get('businessConfigPath') or os.environ.get(prefix + '_CONFIG')
                or ('reminders/config/reminderConfig.json' if name == 'reminders' else 'newsDigest/config/newsDigest.json'))).resolve())
            if name == 'reminders':
                LegacyReminderSettings(root).ensure_config(env[prefix + '_CONFIG'])
        if name == 'video':
            env['SYNLOVE_VIDEO_DATA_ROOT'] = str(root)
            env['SYNLOVE_VIDEO_CONFIG'] = str((root / (cfg.get('businessConfigPath') or
                os.environ.get('SYNLOVE_VIDEO_CONFIG') or 'videoDigest/config/videoDigest.json')).resolve())
        return ServiceHost(name, registry, root=root, worker_env=env,
            readiness=PluginReadiness(root, name, registry), crawler_default='browser' if name == 'crawler' else None)

    @staticmethod
    def run():
        """无参数；解析显式部署参数并注册退出信号，只关闭当前实例自己的HTTP循环。"""
        parser = argparse.ArgumentParser()
        parser.add_argument('service', choices=PluginRuntime.SERVICES)
        parser.add_argument('--data-root', required=True)
        parser.add_argument('--config', required=True)
        parser.add_argument('--host', default='127.0.0.1')
        parser.add_argument('--port', type=int)
        args = parser.parse_args()
        registry = ServiceCatalog(args.config)
        host = PluginRuntime.create_host(args.service, registry, args.data_root)
        from services.LogBus import bind
        os.environ.setdefault('SYNLOVE_LOG_DIR', str(Path(args.data_root).resolve() / 'runtime/logs'))
        bind('business-' + args.service, args.data_root)

        def stop(signum, frame):
            """signum/frame为退出信号；由独立线程关闭HTTP，避免循环线程自锁。"""
            if host.server:
                threading.Thread(target=host.server.shutdown, daemon=True).start()

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        host.serve(args.host, args.port or registry.get_service(args.service)['port'])


if __name__ == '__main__':
    PluginRuntime.run()
