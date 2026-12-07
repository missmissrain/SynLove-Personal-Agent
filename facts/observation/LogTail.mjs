/** 事实服务日志尾部查询。runtime 为日志目录，name 为固定日志名，lines 默认 200。 */
import { open } from 'node:fs/promises'
import { join } from 'node:path'

const logs = {
  probe: ['微信链路探针', 'weixin-probe.log'],
  llm: ['模型请求（含 token 用量）', 'llm-probe.log'],
  harness: ['harness 运行日志', 'harness-run.log'],
  opencode: ['opencode server', 'opencode-server.log'],
}

export async function read_log(runtime, name = 'probe', lines = 200) {
  if (!Object.hasOwn(logs, name)) throw new RangeError('未知日志')
  const [label, file] = logs[name]
  const path = join(runtime, file)
  const count = Math.max(1, Math.min(1000, Math.trunc(Number(lines) || 200)))
  const handle = await open(path, 'r').catch(error => { if (error.code !== 'ENOENT') throw error })
  if (!handle) return { name: label, path, exists: false, text: '' }
  try {
    const { size } = await handle.stat()
    const buffer = Buffer.alloc(Math.min(size, 512 * 1024))
    const { bytesRead } = await handle.read(buffer, 0, buffer.length, size - buffer.length)
    const rows = buffer.subarray(0, bytesRead).toString('utf8').split('\n')
    if (size > buffer.length) rows.shift()
    return { name: label, path, exists: true, text: rows.slice(-(count + Number(rows.at(-1) === ''))).join('\n') }
  } finally { await handle.close() }
}
