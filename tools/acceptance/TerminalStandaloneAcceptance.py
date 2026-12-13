"""功能：构建PC终端独立发布ZIP，脱离主仓运行交付测试及真实客户端。
实现：隔离Python环境、核对模块来源；回环签名中继重复派单验证心跳与执行去重。
注册参数：--terminal-root为设备源码根，--out为结果根；默认当前主仓旁设备仓及本仓runtime。
只生成本轮临时身份，不接线上设备、麦克风、屏幕或播放器，不修改生产配置。
"""
import argparse
import hashlib
import json
import os
import socket
import sys
import threading
import time
import zipfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessSpec import ProcessSpec
from kernel.terminal.DeviceIdentity import DeviceIdentity
from kernel.transport.BoundedHttpServer import BoundedHttpServer
from tools.acceptance.TerminalRelayFixture import TerminalRelayFixture


class TerminalStandaloneAcceptance:
    """所有进程、监听和文件均属于新建验收目录。"""

    def __init__(self, terminal_root, out):
        """terminal_root为交付源码，out为输出父目录；每次新建目录，不覆盖已有结果。"""
        self.terminal=Path(terminal_root).resolve()
        self.out=Path(out).resolve()/('TerminalStandalone-'+str(time.time_ns()))
        self.out.mkdir(parents=True)
        self.manager=ProcessManager(ROOT,self.out)

    def run_acceptance(self):
        """无参数；打包、隔离测试、运行真实CLI并验证签名心跳和重复命令只执行一次。"""
        archive=self.out/'TerminalSource.zip'
        built=self.manager.run([sys.executable,'-X','utf8',str(self.terminal/'scripts/BuildRelease.py'),
            '--kernel-root',str(ROOT/'kernel'),'--output',str(archive)],timeout=30,check=True)
        (self.out/'打包日志.log').write_bytes(built.stdout+built.stderr)
        package=self.out/'DevicePackage'
        package.mkdir()
        with zipfile.ZipFile(archive) as bundle:
            for name in bundle.namelist():
                if not (package/name).resolve().is_relative_to(package):
                    raise ValueError('归档路径越界')
                if name.startswith(('privateKeys/','runtime/')) or name.endswith('.pem'):
                    raise ValueError('归档混入运行身份')
            bundle.extractall(package)
            entries=len(bundle.namelist())
        env=dict(os.environ)
        env.pop('PYTHONPATH',None)
        for key in list(env):
            if key.startswith(('SYNLOVE_','DSH_')):
                env.pop(key)
        env['PYTHONUTF8']='1'
        program=("import sys,pathlib,unittest;sys.path.insert(0,'.');"
                 "suite=unittest.defaultTestLoader.discover('tests',pattern='*Tests.py');"
                 "result=unittest.TextTestRunner(verbosity=2).run(suite);"
                 "base=pathlib.Path('.').resolve();"
                 "leaks=[name for name,module in list(sys.modules.items()) if name.startswith(('kernel','terminalConnection')) "
                 "and getattr(module,'__file__',None) and not pathlib.Path(module.__file__).resolve().is_relative_to(base)];"
                 "print('MODULE_PROVENANCE='+str(leaks));sys.exit(0 if result.wasSuccessful() and not leaks else 1)")
        tested=self.manager.run([sys.executable,'-I','-X','utf8','-c',program],cwd=package,env=env,timeout=90)
        (self.out/'独立交付回归.log').write_bytes(tested.stdout+tested.stderr)
        if tested.returncode:
            raise RuntimeError('独立包回归失败，查本轮日志：'+str(self.out))
        identity=DeviceIdentity(self.out/'FixtureServer.pem')
        device_key=self.out/'FixtureDevice.pem'
        executed=self.out/'ExecutionCount.txt'
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0))
            port=listener.getsockname()[1]
        server=BoundedHttpServer(('127.0.0.1',0),TerminalRelayFixture)
        server.identity,server.device_key,server.device=identity,device_key,'isolatedStandalone'
        server.heartbeats,server.results,server.events,server.errors=[],[],[],[]
        command={'id':'1234567890abcdef1234567890abcdef','type':'cmd',
            'params':{'command':'echo standalone-pass>>"'+str(executed)+'"'},'expiresAt':time.time()+60}
        server.command=command
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        config={'deviceId':server.device,'keyPath':str(device_key),'serverPublicKey':identity.public_key(),
            'runtimeDir':str(self.out/'ClientRuntime'),'relayURL':'http://127.0.0.1:%d/v1'%server.server_port,
            'relayToken':'standalone-fixture-token','allowLocalTest':True,'port':port,
            'token':'standalone-local-token','shellEnabled':True,'microphoneEnabled':False,
            'screenObservationEnabled':False,'kws':{'pauseSystemAudio':False}}
        config_path=self.out/'FixtureConfig.json'
        config_path.write_text(json.dumps(config),encoding='utf-8')
        result={'ok':False,'zipFiles':entries,'zipSha256':hashlib.sha256(archive.read_bytes()).hexdigest(),
                'isolatedPython':True,'mainAdjacent':False,'moduleProvenance':'package_only',
                'scope':'standalone_release_cli_signed_loopback_no_real_devices'}
        try:
            child=self.manager.spawn(ProcessSpec('standalone-client',[sys.executable,'-I','-X','utf8',
                str(package/'scripts/RunTerminal.py'),'--role','client','--config',str(config_path)],
                cwd=package,env=env,log_path=self.out/'客户端日志.log'))
            deadline=time.monotonic()+25
            while time.monotonic()<deadline:
                if child.poll() is not None:
                    raise RuntimeError('独立CLI提前退出，查本轮客户端日志')
                if len(server.heartbeats)>=4 and server.results:
                    break
                time.sleep(.1)
            if server.errors or not server.results or len(server.heartbeats)<4:
                raise RuntimeError('独立CLI未完成签名心跳/结果交接')
            status=json.loads((self.out/'ClientRuntime/status.json').read_text(encoding='utf-8'))
            if not status['connected']:
                raise RuntimeError('独立CLI未持续连接')
            if executed.read_text(encoding='utf-8').strip().splitlines()!=['standalone-pass']:
                raise RuntimeError('重复命令被执行超过一次')
            if not any(row.get('id')==command['id'] and row.get('result',{}).get('ok') for row in server.results):
                raise RuntimeError('缺少真实命令成功回执')
            result.update(ok=True,signedHeartbeats=len(server.heartbeats),executionCount=1,
                          resultAcknowledged=True,clientConnected=True)
        finally:
            result['stopped']=self.manager.stop('standalone-client',tree=True)
            server.shutdown()
            server.server_close()
            worker.join(5)
            with socket.socket() as check:
                result['portReleased']=check.connect_ex(('127.0.0.1',port))!=0
            (self.out/'独立发布验收.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
            print(json.dumps({'output':str(self.out),**result},ensure_ascii=False),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--terminal-root',default=str(ROOT.parent/'terminal-pc'))
    parser.add_argument('--out',default=str(ROOT/'runtime/StandaloneAcceptance'))
    args=parser.parse_args()
    TerminalStandaloneAcceptance(args.terminal_root,args.out).run_acceptance()
