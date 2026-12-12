/**
 * 控制台测试使用的真实 Facts 客户端。参数 root 为临时项目目录。
 * Python 默认从 PATH 解析，可通过 SYNLOVE_TEST_PYTHON 指定。
 */
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createServer } from 'node:http'
import { createInterface } from 'node:readline'
import { fileURLToPath } from 'node:url'

/** root 为临时项目目录。返回真实 HTTP 客户端和关闭方法。 */
export async function start_facts(root, providers = []) {
  const models = createServer((req, res) => {
    if (req.url !== '/v1/config/models') { res.writeHead(404); res.end(); return }
    res.writeHead(200, { 'Content-Type': 'application/json' })
    res.end(JSON.stringify({ providers }))
  })
  await new Promise(resolve => models.listen(0, '127.0.0.1', resolve))
  const modelhub = `http://127.0.0.1:${models.address().port}`
  const script = fileURLToPath(new URL('./FactsObservationFixture.py', import.meta.url))
  const child = spawn(process.env.SYNLOVE_TEST_PYTHON || 'python', ['-X', 'utf8', script, root], {
    env: { ...process.env, SYNLOVE_SERVICE_CONFIG: '', SYNLOVE_TEST_MODELHUB_URL: modelhub },
    stdio: ['pipe', 'pipe', 'inherit'], windowsHide: true,
  })
  const exited = once(child, 'close')
  const lines = createInterface({ input: child.stdout })
  const close = async () => {
    child.stdin.end()
    const [code] = await exited
    await new Promise(resolve => models.close(resolve))
    if (code !== 0) throw new Error('Facts 测试进程异常退出')
  }
  try {
    const port = await Promise.race([
      once(lines, 'line', { signal: AbortSignal.timeout(6000) }).then(([line]) => Number(line)),
      exited.then(() => { throw new Error('Facts 测试进程启动失败') }),
    ])
    const base = 'http://127.0.0.1:' + port
    return {
      base, close,
      /** method/path/body 为实际请求，保留 Facts 返回的状态码。 */
      async request(method, path, body) {
        const response = await fetch(base + path, {
          method, redirect: 'error', signal: AbortSignal.timeout(25000),
          ...(body === undefined ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
        })
        return { status: response.status, value: await response.json() }
      },
    }
  } catch (error) {
    await close().catch(() => {})
    throw error
  } finally {
    lines.close()
  }
}
