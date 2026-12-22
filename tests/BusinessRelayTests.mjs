/**
 * 功能：验证 Hub、Node、统一插件 HTTP 与 Python 客户端的真实远端闭环。
 * 实现：临时附件目录与随机回环端口；只发现工具、传文件和触发预期错误。
 * 注册参数：SYNLOVE_TEST_BACKEND_ROOT、SYNLOVE_TEST_RELAY_ROOT、SYNLOVE_TEST_PYTHON 可覆盖测试依赖。
 */
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { createServer } from 'node:http'
import { spawn } from 'node:child_process'
import { mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve, dirname, delimiter } from 'node:path'
import { fileURLToPath } from 'node:url'
import { setTimeout as delay } from 'node:timers/promises'

class BusinessRelayTests {
  /** 无参数；解析仓库、临时目录和已配置解释器。 */
  constructor() {
    this.agent = resolve(dirname(fileURLToPath(import.meta.url)), '..')
    this.backend = process.env.SYNLOVE_TEST_BACKEND_ROOT || resolve(this.agent, '../backend-service')
    this.relay = process.env.SYNLOVE_TEST_RELAY_ROOT || resolve(this.agent, 'terminalService/relayHub')
    this.python = process.env.SYNLOVE_TEST_PYTHON || 'D:/py39/python.exe'
    this.temp = mkdtempSync(join(tmpdir(), 'SynLovePluginRelay-'))
    this.token = 'isolated-plugin-relay-key'
    this.children = []
  }

  /** fn 为异步就绪条件，timeout 为毫秒；超时保留真实错误。 */
  async wait_until(fn, timeout = 12000) {
    const deadline = Date.now() + timeout
    while (Date.now() < deadline) {
      if (await Promise.resolve().then(fn).catch(error => { this.lastError = String(error); return false })) return
      await delay(100)
    }
    throw new Error(`等待隔离服务超时：${this.lastError || '未返回错误'}`)
  }

  /** command/args/env 为固定子进程参数；返回进程与有界输出读取。 */
  run_process(command, args, env = {}) {
    const child = spawn(command, args, { cwd: this.agent, windowsHide: true,
      env: { ...process.env, ...env, PYTHONUTF8: '1' }, stdio: ['ignore', 'pipe', 'pipe'] })
    child.stderr.on('data', data => { this.lastError = String(data).slice(-3000) })
    this.children.push(child)
    return child
  }

  /** 无参数；占用并释放回环随机端口，交给 Python 插件服务。 */
  async free_port() {
    const server = createServer()
    await new Promise(done => server.listen(0, '127.0.0.1', done))
    const port = server.address().port
    await new Promise(done => server.close(done))
    return port
  }

  /** 无参数；经真实 Hub/Node 测两项插件权限、附件、断线和关闭路由。 */
  async run_tests() {
    const require = createRequire(import.meta.url)
    const { hubServer } = require(join(this.relay, 'dist/hub/hubServer.js'))
    const { load_hub_config } = require(join(this.relay, 'dist/common/configLoader.js'))
    const { logger } = require(join(this.relay, 'dist/common/logger.js'))
    const { nodeAgent } = require(join(this.backend, 'relayNode/dist/nodes/nodeAgent.js'))
    const { build_runner_from_config } = require(join(this.backend, 'relayNode/dist/nodes/localClients.js'))
    const port = await this.free_port()
    const program = [
      'import sys',
      'from pathlib import Path',
      'from types import SimpleNamespace',
      'from functools import partial',
      'from http.server import ThreadingHTTPServer',
      'from pluginService.service.PluginServiceApp import PluginServiceApp',
      'from pluginService.service.PluginHttpHandler import PluginHttpHandler',
      'from kernel.storage.ArtifactStore import ArtifactStore',
      'from pluginService.service.mcp.PluginMcp import PluginMcp',
      'root=Path(sys.argv[1]); data=Path(sys.argv[2]); port=int(sys.argv[3]); token=sys.argv[4]',
      'files=ArtifactStore(data/"files")',
      'app=PluginServiceApp(root/"pluginService", data_roots={"video":data,"crawler":data}, data_configs={"video":{"artifactStore":files}})',
      'service=SimpleNamespace(token=token,app=app,mcp=PluginMcp(app),files=files,server=None)',
      'server=ThreadingHTTPServer(("127.0.0.1",port),partial(PluginHttpHandler,service=service))',
      'service.server=server;server.serve_forever()',
    ].join('\n')
    this.plugin = this.run_process(this.python, ['-X', 'utf8', '-c', program,
      this.agent, this.temp, String(port), this.token],
      { PYTHONPATH: [this.agent, process.env.PYTHONPATH].filter(Boolean).join(delimiter) })
    await this.wait_until(async () => {
      if (this.plugin.exitCode !== null) throw new Error(this.lastError || '插件进程退出')
      return (await fetch(`http://127.0.0.1:${port}/health`)).ok
    })
    const factsPort = await this.free_port()
    const factsProgram = [
      'import sys',
      'from pathlib import Path',
      'from facts.FactsService import FactsService',
      'from facts.notifications.NotificationApi import NotificationApi',
      'root=Path(sys.argv[1]);port=int(sys.argv[2])',
      'FactsService(root,port=port,notifications=NotificationApi(root,{})).serve_forever()',
    ].join('\n')
    this.facts = this.run_process(this.python, ['-X', 'utf8', '-c', factsProgram,
      this.temp, String(factsPort)], { PYTHONPATH: [this.agent, this.backend,
        process.env.PYTHONPATH].filter(Boolean).join(delimiter) })
    await this.wait_until(async () => {
      if (this.facts.exitCode !== null) throw new Error(this.lastError || '事实进程退出')
      return (await fetch(`http://127.0.0.1:${factsPort}/health`)).ok
    })
    const log = new logger('isolated-plugin-relay', { level: 'error' })
    const hubFile = join(this.temp, 'hub.json')
    writeFileSync(hubFile, JSON.stringify({ host: '127.0.0.1', port: 1, token: this.token }))
    this.hub = new hubServer({ ...load_hub_config(hubFile), host: '127.0.0.1',
      token: this.token, taskTimeoutSeconds: 20, maxAttempts: 1, logFile: '' }, log)
    const hubPort = (await this.hub.start(0)).port
    const baseURL = `http://127.0.0.1:${hubPort}/v1`
    const capabilities = ['video', 'webCollection', 'facts', 'plugins']
    const workers = Object.fromEntries(capabilities.map(name => [name, {
      mode: name === 'facts' ? 'synlove-business' : 'synlove-plugin',
      baseUrl: `http://127.0.0.1:${name === 'facts' ? factsPort : port}`,
      apiKeyEnv: 'SYNLOVE_TEST_PLUGIN_RELAY_KEY', timeoutMs: 10000,
    }]))
    process.env.SYNLOVE_TEST_PLUGIN_RELAY_KEY = this.token
    const cfg = { nodeId: 'isolated-plugin-node', name: 'isolated', token: this.token,
      hubUrl: `ws://127.0.0.1:${hubPort}/ws/node`, heartbeatSeconds: 1,
      reconnectMinMs: 100, reconnectMaxMs: 300, logFile: '',
      capabilities: capabilities.map(name => ({ name, priority: 1, concurrency: 3 })), workers }
    this.node = new nodeAgent(cfg, build_runner_from_config(cfg, log).runner, log)
    this.node.start()
    await this.wait_until(async () => {
      const catalog = await (await fetch(baseURL + '/capabilities',
        { headers: { Authorization: 'Bearer ' + this.token } })).json()
      const ready = capabilities.every(name => catalog.capabilities.some(row => row.name === name && row.nodes > 0))
      if (!ready) this.lastError = JSON.stringify({ catalog, node: this.node.status() })
      return ready
    })
    const source = join(this.temp, 'clip.mp4')
    writeFileSync(source, Buffer.from('isolated relay media'))
    const clientFile = join(this.temp, 'client.json')
    writeFileSync(clientFile, JSON.stringify({ baseURL, transport: 'relay', relayCapability: 'video',
      serviceProtocol: 'plugin', management: 'external', apiKeyEnv: 'SYNLOVE_TEST_PLUGIN_RELAY_KEY',
      timeoutSeconds: 20 }))
    const script = [
      'import json,sys',
      'from pathlib import Path',
      'from kernel.transport.ServiceTransport import ServiceTransport',
      'cfg=json.loads(Path(sys.argv[1]).read_text())',
      'video=ServiceTransport(cfg)',
      'listing=video.call({"jsonrpc":"2.0","id":1,"method":"tools/list"})',
      'assert {row["name"] for row in listing["result"]["tools"]}=={"video_digest","video_download"},listing',
      'key=video.upload(sys.argv[2]);assert video.download(key)==Path(sys.argv[2]).read_bytes()',
      'cross=video.call({"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"crawler_fetch","arguments":{"url":"https://example.com"}}})',
      'assert "error" in cross,cross',
      'cfg["relayCapability"]="webCollection";crawler=ServiceTransport(cfg)',
      'listing=crawler.call({"jsonrpc":"2.0","id":3,"method":"tools/list"})',
      'names={row["name"] for row in listing["result"]["tools"]}',
      'assert "crawler_fetch" in names and "video_digest" not in names,names',
      'cfg["relayCapability"]="facts";cfg.pop("serviceProtocol")',
      'from facts.NotificationClient import NotificationClient',
      'facts=NotificationClient(config=cfg)',
      'ident=facts.enqueue("隔离通知","relay-notice-one")',
      'assert facts.enqueue("隔离通知","relay-notice-one")==ident',
      'assert any(row["id"]==ident for row in facts.pending())',
      'assert facts.acknowledge(ident)["acknowledged"] is True',
      'assert not facts.pending()',
      'print(json.dumps({"upload":True,"download":True,"scope":True,"facts":True}))',
    ].join('\n')
    const result = await new Promise((done, reject) => {
      const child = this.run_process(this.python, ['-X', 'utf8', '-c', script, clientFile, source],
        { PYTHONPATH: [this.agent, process.env.PYTHONPATH].filter(Boolean).join(delimiter) })
      let out = '', err = ''
      child.stdout.on('data', data => { out = (out + data).slice(-10000) })
      child.stderr.on('data', data => { err = (err + data).slice(-10000) })
      child.on('error', reject)
      child.on('exit', code => code === 0 ? done(out) : reject(new Error(err + out)))
    })
    assert.deepEqual(JSON.parse(result.trim()), { upload: true, download: true, scope: true, facts: true })
    for (const [name, args] of [
      ['weather_search', { name: 'Hangzhou' }],
      ['weather_forecast', { latitude: 30.27, longitude: 120.16 }],
      ['crawler_fetch', {}],
    ]) {
      const started = performance.now()
      const cpu = process.cpuUsage()
      const input = { mcp: { jsonrpc: '2.0', id: name, method: 'tools/call',
        params: { name, arguments: args } } }
      const headers = { Authorization: 'Bearer ' + this.token, 'Content-Type': 'application/json' }
      if (name === 'weather_search') {
        const missing = await fetch(baseURL + '/tasks', { method: 'POST', headers,
          body: JSON.stringify({ capability: 'synlove.nonexistent.test', input: {} }) })
        assert.equal(missing.status, 503)
        const missingBody = await missing.json()
        assert.equal(missingBody.error?.code, 'capability_offline')
      }
      const pending = await fetch(baseURL + '/tasks', { method: 'POST', headers,
        body: JSON.stringify({ capability: 'plugins', input }) })
      assert.equal(pending.ok, true)
      const task = await pending.json()
      let receipt
      await this.wait_until(async () => {
        receipt = await (await fetch(baseURL + '/tasks/' + task.id, { headers })).json()
        return ['done', 'failed'].includes(receipt.status)
      })
      console.log(JSON.stringify({ input, target: 'Hub → business node → Plugins MCP',
        receipt, ms: Math.round(performance.now() - started), cpu: process.cpuUsage(cpu),
        rssBytes: process.memoryUsage().rss }))
      if (name === 'crawler_fetch') {
        assert.equal(receipt.status, 'failed')
        assert.match(JSON.stringify(receipt), /invalid_weather_tool/)
      } else {
        assert.equal(receipt.status, 'done')
        assert.equal(receipt.payload.id, name)
        assert.notEqual(receipt.payload.result.isError, true)
        const value = JSON.parse(receipt.payload.result.content[0].text)
        if (name === 'weather_search') {
          assert.ok(value.results.some(city => city.name === '杭州'))
        } else {
          assert.equal(typeof value.current.temperature_2m, 'number')
        }
      }
    }
    const unsafe = await fetch(baseURL + '/tasks', { method: 'POST', headers: {
      Authorization: 'Bearer ' + this.token, 'Content-Type': 'application/json' },
      body: JSON.stringify({ capability: 'video', input: { method: 'POST', path: '/shutdown' } }) })
    const task = await unsafe.json()
    await this.wait_until(async () => {
      const view = await (await fetch(baseURL + '/tasks/' + task.id,
        { headers: { Authorization: 'Bearer ' + this.token } })).json()
      return view.status === 'failed'
    })
    this.node.simulate_drop()
    await this.wait_until(() => this.node.connected())
    console.log(JSON.stringify({ passed: true, checks: [
      '统一插件工具范围', 'Python经Hub附件上传下载', '跨插件调用拒绝',
      'Facts持久通知入队、幂等与确认', '拒绝远程关闭', '节点断线重连' ], temp: this.temp }))
  }

  /** 无参数；只关闭本测试持有的节点、Hub 和子进程。 */
  async close_resources() {
    this.node?.stop()
    for (const child of this.children) child.kill()
    await this.hub?.stop()
    delete process.env.SYNLOVE_TEST_PLUGIN_RELAY_KEY
  }
}

const test = new BusinessRelayTests()
try { await test.run_tests() }
finally { await test.close_resources() }
