"""功能：测试专用Worker，读取marker路径并派生长驻子进程，以验证整树取消。注册参数：无。"""

import json
import subprocess
import sys
import time
from pathlib import Path


class TreeWorker:
    """只在临时目录启动的隔离进程树夹具。"""

    def run(self):
        """无参数；从标准输入读取测试标记路径，记录子PID并保持运行直到外部回收。"""
        message = json.loads(sys.stdin.buffer.readline())
        child = subprocess.Popen([sys.executable, '-c', 'import time;time.sleep(30)'])
        Path(message['marker']).write_text(str(child.pid), encoding='utf-8')
        time.sleep(30)


if __name__ == '__main__':
    TreeWorker().run()
