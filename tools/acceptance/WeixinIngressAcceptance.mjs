/** 功能：通过真实 Channels 连接器协议夹具验收微信 iLink 入站传输。
 * 实现：启动随机本机 HTTP 服务，使用生产 IlinkClient 与 WeixinIngress，记录回执、耗时、资源和原始帧。
 * 注册参数：node tools/acceptance/WeixinIngressAcceptance.mjs；仅使用隔离回环端口，不连接真实微信账号。
 */
import { createServer } from 'node:http'
import { once } from 'node:events'
import { performance } from 'node:perf_hooks'
import { IlinkClient } from '../../backend/packages/webhook/webhook-weixin/lib/types/api/ilinkClient.js'
import { WeixinIngress } from '../../backend/packages/webhook/webhook-weixin/lib/types/transport/weixinIngress.js'
import { resourceUsage } from 'node:process'
import { writeFile } from 'node:fs/promises'

class WeixinIngressAcceptance {
  /** 创建隔离验收状态。 */
  constructor() {
    this.frames = []
    this.observations = []
    this.mode = 'messages'
    this.started = performance.now()
    this.server = createServer((request, response) => this.handle(request, response))
  }

  /** 处理 Channels 连接器协议请求并返回固定 iLink 回执。 */
  async handle(request, response) {
    let raw = ''
    for await (const chunk of request) raw += chunk
    const frame = raw ? JSON.parse(raw) : {}
    this.frames.push({ path: request.url, frame })
    response.setHeader('Content-Type', 'application/json')
    if (request.url?.endsWith('/bootstrap')) {
      response.end(JSON.stringify({ service: 'channels', protocol: 1, connectorProtocol: 1 }))
      return
    }
    if (!request.url?.endsWith('/call')) {
      response.statusCode = 404
      response.end(JSON.stringify({ error: 'unknown_path' }))
      return
    }
    let value
    if (frame.action === 'weixin.notify_start' || frame.action === 'weixin.notify_stop') value = { ok: true }
    else if (frame.action === 'weixin.get_updates') {
      if (this.mode === 'auth') value = { ret: 401, errmsg: 'token expired' }
      else if (this.mode === 'network') {
        response.destroy(new Error('fixture network reset'))
        return
      } else value = { ret: 0, errcode: 0, get_updates_buf: 'cursor-2', msgs: [{
        from_user_id: 'wx-fixture-user', message_id: 'wx-fixture-message', create_time_ms: 1770000000000,
        context_token: 'fixture-context', item_list: [{ type: 1, text_item: { text: '隔离微信文字入站' } }]
      }] }
    } else value = {}
    response.end(JSON.stringify({ service: 'channels', protocol: 1, ok: true, value }))
  }

  /** 记录一次真实调用的输入、目标、回执、耗时与进程资源。 */
  record(phase, input, receipt, started) {
    this.observations.push({ phase, target: '本机 Channels 连接器协议 → IlinkClient → WeixinIngress', input, receipt,
      elapsedMs: Math.round(performance.now() - started), rssBytes: process.memoryUsage().rss,
      userCpuMicros: resourceUsage().userCPUTime })
  }

  /** 运行成功、网络失败、鉴权失败三组真实生产传输场景。 */
  async run() {
    this.server.listen(0, '127.0.0.1')
    await once(this.server, 'listening')
    const base = `http://127.0.0.1:${this.server.address().port}/v1/connectors`
    const token = 'a'.repeat(64)
    const client = new IlinkClient({ base_url: base, token })
    const ingress = new WeixinIngress({ client, observer: {
      on_error: error => this.record('observer.error', {}, String(error), this.started),
      on_status: (status, detail) => this.record('observer.status', {}, { status, detail }, this.started)
    } })
    let started = performance.now(); await ingress.notify_start(); this.record('notify_start', {}, { ok: true }, started)
    started = performance.now(); const message = await ingress.poll('cursor-1'); this.record('messages', { cursor: 'cursor-1' }, message, started)
    if (message.kind !== 'messages' || message.cursor !== 'cursor-2' || message.messages[0].text !== '隔离微信文字入站') throw new Error('微信消息规范化回执不符合预期')
    this.mode = 'network'; started = performance.now(); const network = await ingress.poll('cursor-2'); this.record('network_error', { cursor: 'cursor-2' }, network, started)
    if (network.kind !== 'protocol_error') throw new Error('网络失败未分类为 protocol_error')
    this.mode = 'auth'; started = performance.now(); const auth = await ingress.poll('cursor-2'); this.record('auth_error', { cursor: 'cursor-2' }, auth, started)
    if (auth.kind !== 'auth_required') throw new Error('鉴权失败未分类为 auth_required')
    started = performance.now(); await ingress.notify_stop(); this.record('notify_stop', {}, { ok: true }, started)
    await new Promise(resolve => this.server.close(resolve))
    const evidence = { schema: 1, generatedAt: new Date().toISOString(), status: 'passed', source: 'update-20261130',
      input: { command: 'node tools/acceptance/WeixinIngressAcceptance.mjs', target: base, isolated: true },
      result: { observations: this.observations, rawFrames: this.frames, totalElapsedMs: Math.round(performance.now() - this.started),
        processRssBytes: process.memoryUsage().rss },
      limits: ['未连接真实微信账号', '未声称外部平台发送通过'] }
    await writeFile('docs/证据/微信iLink入站传输与错误分类实测20261216.json', JSON.stringify(evidence, null, 2), 'utf8')
    for (const item of this.observations) console.log(JSON.stringify(item, null, 2))
  }
}

await new WeixinIngressAcceptance().run()
