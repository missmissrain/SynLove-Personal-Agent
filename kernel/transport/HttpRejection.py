"""功能：HTTP提前拒绝请求时有界消费JSON请求体，避免Windows关闭未读输入而丢失状态码。
实现：仅消费无Transfer-Encoding、已声明且不超过1MiB的POST正文；不解析JSON、不访问业务。
注册参数：handler为HTTP处理器，reply为所属序列化回调；超限/未知长度仍直接拒绝，不读取大文件。
"""


class HttpRejection:
    """共享拒绝出口；不重试写操作，不把401改成成功或弱化鉴权。"""

    @staticmethod
    def send(handler, reply, code, value):
        """handler/reply为请求与回执函数，code/value为拒绝状态和正文；消费范围只限1MiB。"""
        if handler.command == 'POST' and not handler.headers.get('Transfer-Encoding'):
            try:
                size = int(handler.headers.get('Content-Length', '0'))
            except ValueError:
                size = 0
            if 0 < size <= 1024 * 1024:
                timeout = handler.connection.gettimeout()
                try:
                    handler.connection.settimeout(min(timeout, 1) if timeout is not None else 1)
                    while size:
                        chunk = handler.rfile.read(min(size, 65536))
                        if not chunk:
                            break
                        size -= len(chunk)
                except OSError:
                    handler.close_connection = True
                finally:
                    handler.connection.settimeout(timeout)
        return reply(code, value)
