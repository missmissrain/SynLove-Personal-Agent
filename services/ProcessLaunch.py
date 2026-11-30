"""子进程启动工具：实现已移入 kernel.process.ProcessLaunch，此文件仅保留导入兼容。"""

from kernel.process.ProcessLaunch import *  # noqa: F401,F403
from kernel.process.ProcessLaunch import (  # noqa: F401
    console_python,
    creation_flags,
    run_hidden,
    spawn_hidden,
    startup_info,
)
