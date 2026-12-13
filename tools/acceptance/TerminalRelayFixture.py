"""功能：独立终端发布验收的回环中继夹具，只交换本轮已签名测试信封。
实现：模拟VPS任务完成回执，保存已验证心跳、命令结果与通知确认；不连线上终端。
注册参数：server.identity/device_key/device/command由验收器注入，全部为新建临时测试身份。
"""
import json
from http.server import BaseHTTPRequestHandler
from kernel.terminal.DeviceIdentity import DeviceIdentity


class TerminalRelayFixture(BaseHTTPRequestHandler):
    """仅供验收使用的任务协议服务端。"""

    def do_POST(self):
        """无参数；验证设备心跳签名，重复下发同一命令并签名确认已接收结果。"""
        try:
            if self.path != '/v1/tasks':
                return self.reply(404, {'ok':False})
            size=int(self.headers.get('Content-Length','0'))
            if not 0<size<1024*1024:
                return self.reply(413, {'ok':False})
            value=json.loads(self.rfile.read(size))
            key=DeviceIdentity(self.server.device_key).public_key()
            body=DeviceIdentity.verify_envelope(key,value['input'],self.server.device)
            if body.get('op')!='heartbeat':
                return self.reply(400, {'ok':False})
            self.server.heartbeats.append(body)
            events=body.get('events',[])
            results=body.get('results',[])
            self.server.results.extend(results)
            self.server.events.extend(events)
            payload=self.server.identity.sign_envelope(self.server.device, {
                'ok':True,'settings':{},'accepted':[row['id'] for row in events],
                'acceptedResults':[row['id'] for row in results], 'commands':[self.server.command]})
            self.reply(200, {'id':'standalone-fixture','status':'done','payload':payload})
        except Exception as error:
            self.server.errors.append(type(error).__name__)
            self.reply(400, {'ok':False,'error':type(error).__name__})

    def reply(self, status, value):
        """status/value为HTTP状态及夹具结果；不输出原始信封或凭据。"""
        data=json.dumps(value).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self,*_args):
        """_args为HTTP日志；本轮证据仅记录计数，不记录原始内容。"""
        return
