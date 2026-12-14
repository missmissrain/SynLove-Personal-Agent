"""兼容入口：旧服务仍从此模块导入，但实现统一收束到 kernel/diagnostics。

功能：保留 bind、capture_stdio、install_excepthook 三个历史入口；实际日志、模块开关、
trace 上下文、JSONL 观测和 Langfuse 导出均由 LogManager 管理。注册参数与默认值与
kernel.diagnostics.LogManager 相同。
"""
import sys

from kernel.diagnostics.LogManager import LogManager


def log_dir(root):
    """root 为项目根；返回统一日志目录。"""
    return LogManager(root).directory


def bind(service, root, level="INFO"):
    """service 为服务名、root 为项目根；返回统一 logger，并挂载 manager。"""
    manager = LogManager(root, service, level)
    logger = manager.logger()
    logger._synlove_manager = manager
    return logger


def manager(logger):
    """logger 为 bind 返回的 logger；返回其统一日志管理器。"""
    value = getattr(logger, "_synlove_manager", None)
    if value is None:
        raise ValueError("logger 不是由 LogBus.bind 创建")
    return value


def capture_stdio(service, root):
    """service 为服务名、root 为项目根；pythonw 无标准输出时写入统一目录。"""
    if sys.stdout is not None and sys.stderr is not None:
        return
    directory = log_dir(root)
    directory.mkdir(parents=True, exist_ok=True)
    stream = open(directory / (str(service) + ".console.log"), "ab", buffering=0)
    wrapper = _io_wrapper(stream)
    if sys.stdout is None:
        sys.stdout = wrapper
    if sys.stderr is None:
        sys.stderr = wrapper


def _io_wrapper(stream):
    """stream 为二进制文件；返回 UTF-8 行缓冲文本流。"""
    import io
    return io.TextIOWrapper(stream, encoding="utf-8", line_buffering=True)


def install_excepthook(logger):
    """logger 为统一 logger；未捕获异常写入日志和诊断事件。"""
    log_manager = manager(logger)

    def handle(exc_type, exc_value, exc_tb):
        """exc_type/exc_value/exc_tb 为标准异常三元组；记录错误并交给默认钩子。"""
        logger.error("未捕获异常", exc_info=(exc_type, exc_value, exc_tb))
        log_manager.exception("uncaught_exception", exc_value)
        sys.__excepthook__(exc_type, exc_value, exc_tb)

    sys.excepthook = handle
