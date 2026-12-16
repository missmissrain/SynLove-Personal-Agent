"""功能：在编码插件内适配 OpenCode CLI 主版本的命令参数。
实现：通过公共进程管理器检测版本，缓存六十秒；2.x 使用共享 server 参数。
注册参数：manager 为进程管理器；bin 为配置中的原生可执行文件。
"""
import re
import time


class OpenCodeCommand:
    """OpenCode CLI 版本探测和参数兼容层。"""

    def __init__(self, manager):
        """manager 为公共进程管理器；版本探测与实际运行使用同一进程入口。"""
        self.manager = manager
        self.cache = {}

    def major_version(self, binary, env):
        """binary/env 为原生 CLI 与环境；返回主版本，无法确认时显式失败。"""
        old = self.cache.get(binary)
        if old and time.monotonic() - old[1] < 60:
            return old[0]
        result = self.manager.run([binary, "--version"], env=env, timeout=10)
        if result.returncode:
            raise RuntimeError("OpenCode CLI 版本探测失败")
        match = re.search(r"(?:^|\s)v?(\d+)\.\d+\.\d+(?=\s|[-+]|$)",
                          result.stdout.decode("utf-8", "replace"))
        if not match:
            raise RuntimeError("无法确认 OpenCode CLI 版本")
        major = int(match.group(1))
        self.cache[binary] = (major, time.monotonic())
        return major

    def adapt_args(self, binary, command, server, env):
        """binary/command/server/env 为 CLI 与目录注入服务地址；按版本返回适配命令。"""
        if self.major_version(binary, env) < 2:
            return command
        output = [binary]
        index = 1
        while index < len(command):
            part = command[index]
            if part == "--dir":
                index += 2
                continue
            if part == "--attach":
                output.extend(["--server", server])
                index += 2
                continue
            output.append(part)
            index += 1
        if len(output) > 1 and output[1] == "export":
            output.insert(1, "session")
        return output
