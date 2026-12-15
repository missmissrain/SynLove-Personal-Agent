"""功能：保留 Channels 流式 ASR 客户端的公共导入路径。
实现：复用 kernel 的终端协议与句尾处理。注册参数由共享客户端定义。
"""
from kernel.terminal.runtime.client.StreamingAsrClient import StreamingAsrClient

__all__ = ["StreamingAsrClient"]
