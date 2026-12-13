/** 功能：用真实Cordis装配Core源码/产物，验证Channels失联时独立语音入口与清理。
 * 注册参数：mode为source/built，root为独占临时目录；不创建真实Agent或请求模型。
 */
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { createServer as createNetServer } from 'node:net'
import { createRequire } from 'node:module'
import { join } from 'node:path'

const [mode, root] = process.argv.slice(2)
const require = createRequire(new URL('../backend/package.json', import.meta.url))
const { Context } = require('@deepseek-ai/cordis')
const source = mode === 'source' ? 'src/index.ts' : 'lib/index.js'
const dependency = createServer((_request, response) => { response.writeHead(503); response.end('{}') })
await new Promise(resolve => dependency.listen(0, '127.0.0.1', resolve))
const reservation = createNetServer()
await new Promise(resolve => reservation.listen(0, '127.0.0.1', resolve))
const port = reservation.address().port
await new Promise(resolve => reservation.close(resolve))
const base = `http://127.0.0.1:${dependency.address().port}/v1`
for (const service of ['FACTS', 'PLUGINS', 'CHANNELS']) {
  process.env[`SYNLOVE_${service}_BASE_URL`] = base
  process.env[`SYNLOVE_${service}_API_KEY`] = ''
}
process.env.SYNLOVE_PRIMARY_AGENT_PORT = String(port)
process.env.DSH_HOME = join(root, 'home')
process.env.DSH_WEIXIN_WORKSPACE = root
process.env.DSH_DEFAULT_PROVIDER = 'fixture-proxy'
process.env.DSH_DEFAULT_MODEL = 'fixture-model'
delete process.env.DSH_WEIXIN_PROBE_LOG
const plugin = await import('../backend/packages/core/synlove-core/' + source)
const ctx = new Context()
let agents = 0, models = 0, fiber
ctx.provide('agents', { get() { agents++; throw Error('fixture Agent must remain lazy') } })
ctx.provide('agentPresets', {})
ctx.provide('sessionPersistence', {})
ctx.provide('llm', { listProviders() { models++; throw Error('fixture model must remain lazy') } })
try {
  fiber = ctx.plugin(plugin, { root })
  await fiber
  const response = await fetch(`http://127.0.0.1:${port}/healthz`)
  assert.equal(response.status, 200)
  assert.deepEqual(await response.json(), { ok: true, service: 'core-conversation', protocol: 1 })
  assert.equal(agents, 0)
  assert.equal(models, 0)
  const forbidden = await fetch(`http://127.0.0.1:${port}/healthz`, { headers: { Origin: 'https://example.test' } })
  assert.equal(forbidden.status, 403)
  await forbidden.arrayBuffer()
} finally {
  await fiber?.dispose()
  await ctx.fiber.dispose()
  await new Promise(resolve => dependency.close(resolve))
}
const released = createNetServer()
await new Promise((resolve, reject) => { released.once('error', reject); released.listen(port, '127.0.0.1', resolve) })
await new Promise(resolve => released.close(resolve))
console.log(JSON.stringify({ ok: true, mode, agents, models, released: true }))
