"""功能：统一管理本机模型服务的 GPU 显存探测与启动前等待。

实现：通过公共 ProcessManager 调用 nvidia-smi，不持有模型权重，也不负责启动模型；
ModelHub/启动编排只向本类请求显存事实，探测不可用时按配置允许继续启动。
注册参数：root 为项目根目录；manager 为可注入的 ProcessManager；默认超时时间由调用方提供。
"""

from kernel.process.ProcessManager import ProcessManager


class GpuResourceManager:
    """模型生命周期共享的 GPU 资源门面。"""

    def __init__(self, root, manager=None):
        """root 为项目根目录；manager 为可选公共进程管理器。"""
        self.root = root
        self.manager = manager or ProcessManager(root)

    def free_mb(self):
        """无参数；读取首张 NVIDIA GPU 的空闲显存 MB，探测失败返回 None。"""
        try:
            result = self.manager.run(
                ["nvidia-smi", "--query-gpu=memory.used,memory.total",
                 "--format=csv,noheader,nounits"],
                timeout=15,
            )
            line = (result.stdout or "").strip().splitlines()[0]
            used, total = [int(item.strip()) for item in line.split(",")]
            return total - used
        except (IndexError, TypeError, ValueError, OSError, RuntimeError):
            return None

    def wait_for_free(self, min_free_mb, timeout_s, poll_s=20, sleep_fn=None, print_fn=None):
        """等待至少 min_free_mb 显存；timeout_s 到期返回 False，无法探测时放行。"""
        import time

        sleep_fn = sleep_fn or time.sleep
        print_fn = print_fn or print
        deadline = time.time() + int(timeout_s)
        announced = False
        while True:
            free = self.free_mb()
            if free is None:
                return True
            if free >= int(min_free_mb):
                if announced:
                    print_fn("gpu_free_mb=%d（已等到空闲）" % free)
                return True
            if time.time() >= deadline:
                print_fn("gpu_wait_timeout=free_%dMB<need_%dMB" % (free, int(min_free_mb)))
                return False
            if not announced:
                announced = True
                print_fn("gpu_busy=free_%dMB<need_%dMB，等待显存空闲…" % (free, int(min_free_mb)))
            sleep_fn(min(int(poll_s), max(1, int(deadline - time.time()))))
