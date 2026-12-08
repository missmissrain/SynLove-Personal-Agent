/** 启动临时 Facts HTTP 以测试 QQ 出站。root 为隔离目录，python 为解释器路径。 */
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createInterface } from 'node:readline'
import { QqRemoteOutbox } from '../backend/packages/webhook/webhook-qq/lib/types/QqRemoteOutbox.js'
import { QqStateRemoteClient } from '../backend/packages/webhook/webhook-qq/lib/types/QqStateRemoteClient.js'

/** root 保存临时队列，python 启动 Facts，调用方关闭返回的宿主。 */
export async function start_qq_facts(root, python) {
  const source = `
import sys, threading, time
from pathlib import Path
from facts.FactsService import FactsService
from facts.qq.QqChannelFact import QqChannelFact
from facts.qq.QqRepository import QqRepository
root = Path(sys.argv[1])
service = FactsService(root, port=0, channel_facts={"qq": QqChannelFact(root, QqRepository(root / "qq-state.db"))})
threading.Thread(target=service.serve_forever, daemon=True).start()
while service.server is None:
    time.sleep(0.01)
print(service.server.server_port, flush=True)
sys.stdin.read()
`
  const child = spawn(python, ['-X', 'utf8', '-c', source, root], { stdio: ['pipe', 'pipe', 'inherit'] })
  const lines = createInterface({ input: child.stdout })
  const exited = once(child, 'exit')
  const [port] = await Promise.race([
    once(lines, 'line'),
    exited.then(([code]) => { throw Error('QQ Facts fixture exited: ' + code) }),
  ])
  const options = { base_url: 'http://127.0.0.1:' + port }
  return {
    /** sender 为模拟平台发送器，出站通过实际 HTTP 通讯。 */
    outbox: sender => new QqRemoteOutbox(new QqStateRemoteClient(options), sender, () => {}),
    /** 关闭输入使临时宿主退出。 */
    async close() {
      child.stdin.end()
      await exited
    },
  }
}
