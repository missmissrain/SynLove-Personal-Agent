/**
 * 功能：启动真实 Core 执行会话并验收截图、点击、截图三次 MCP 工具回执。
 * 参数：隔离项目根与只监听回环的像素验证器地址。使用可控模型协议，不连接外部模型。
 */
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { join, resolve } from 'node:path'
import { randomUUID } from 'node:crypto'
import { WorkerSessionFactory } from '../../backend/packages/core/synlove-core/lib/types/agentTasks/WorkerSessionFactory.js'

const require = createRequire(join(process.cwd(), 'backend/package.json'))
const { Context } = require('@deepseek-ai/cordis')
const { LlmAdapter, createUserMessage } = require('@deepseek-ai/dsh-llm')

class VisualCoreModel extends LlmAdapter {
  /** address 为独立像素验证服务的回环地址。 */
  constructor(address) {
    super()
    this.address = address
    this.receipts = []
    this.pending = undefined
  }

  /** options 是真实 Core 执行会话请求。只依赖实际工具响应推进行为。 */
  async *stream(options) {
    const blocks = options.messages.flatMap(message => Array.isArray(message.content) ? message.content : [])
    const results = blocks.filter(block => block.type === 'tool-result')
    const snapshot = 'mcp__remote-cmd__remote_screen_capture'
    const windows = 'mcp__windows__windows_call'
    const names = options.tools.map(tool => tool.name)
    assert.ok(names.includes(snapshot) && names.includes(windows))
    const begin = performance.now()
    const cpu = process.cpuUsage()
    if (this.pending && results.length) {
      const result = results.at(-1)
      assert.equal(result.toolCallId, this.pending.id)
      console.log(JSON.stringify({phase:'core-tool-result',id:this.pending.id,
        ms:Math.round(begin-this.pending.started),cpu:process.cpuUsage(this.pending.cpu),
        isError:!!result.isError,rssBytes:process.memoryUsage().rss}))
    }
    let request
    switch (results.length) {
      case 0:
        request = ['before', snapshot, {target:'visualAcceptanceHost'}]
        break
      case 1: {
        const capture = this.result(results.at(-1))
        this.receipts.push(await this.identify('before',capture))
        request = ['click', windows, {tool:'Click',arguments:{loc:this.receipts[0].point,button:'left',clicks:1}}]
        break
      }
      case 2: {
        const click = this.result(results.at(-1), false)
        assert.match(click, /Single left clicked/)
        this.receipts.push(click)
        request = ['after', snapshot, {target:'visualAcceptanceHost'}]
        break
      }
      case 3: {
        const capture = this.result(results.at(-1))
        const after = await this.identify('after',capture)
        assert.equal(after.clickCount,1)
        assert.deepEqual(after.point,this.receipts[0].point)
        this.receipts.push(after)
        yield {type:'text-delta', index:0, text:'TASK_OUTCOME: succeeded\n点击一次，已通过操作后的截图核实。'}
        yield {type:'finish', reason:{kind:'stop'}}
        console.log(JSON.stringify({phase:'core-final',reply:'点击一次，已通过操作后的截图核实。',receipts:this.receipts,
          ms:Math.round(performance.now()-begin),cpu:process.cpuUsage(cpu),rssBytes:process.memoryUsage().rss}))
        return
      }
      default:
        throw new Error('工具调用超出预定的三步')
    }
    const [id,name,args] = request
    console.log(JSON.stringify({phase:'core-tool',input:{id,name,args},ms:Math.round(performance.now()-begin),
      cpu:process.cpuUsage(cpu),rssBytes:process.memoryUsage().rss}))
    this.pending = {id,started:performance.now(),cpu:process.cpuUsage()}
    yield {type:'tool-call-delta', index:0, id, name, argumentsDelta:JSON.stringify(args)}
    yield {type:'finish', reason:{kind:'tool-calls'}}
  }

  /** block 为工具回执，parse 决定是否解码结构化 JSON。 */
  result(block, parse=true) {
    assert.ok(!block.isError, JSON.stringify(block.content))
    const text = block.content.find(item => item.type === 'text')?.text
    assert.ok(text)
    return parse ? JSON.parse(text) : text
  }

  /** phase 与 capture 为前后帧标记和 Terminal 实际送回 Core 的元数据。 */
  async identify(phase,capture) {
    assert.ok(capture.ok && capture.verified && capture.geometry, JSON.stringify(capture))
    const response = await fetch(this.address, {method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({phase,capture}),signal:AbortSignal.timeout(8000)})
    const value = await response.json()
    assert.equal(response.status,200,JSON.stringify(value))
    return value
  }
}

const root = resolve(process.argv[2])
const model = new VisualCoreModel(process.argv[3])
const ctx = new Context()
let handle
try {
  for (const name of ['session','session-projection','system-prompt','tools','agent','llm','agent-loop','mcp-resources']) {
    const config = name === 'system-prompt' ? {personaPrefix:'隔离测试人格',includeRuntimeContext:false}
      : name === 'tools' ? {mode:'native'} : name === 'agent-loop' ? {agents:[]} : undefined
    await ctx.plugin(require('@deepseek-ai/dsh-'+name).default,config)
  }
  ctx.provide('agentPresets',{resolve:async()=>({id:'task-worker'}),mount:async()=>{}})
  ctx.llm.registerAdapter(['visual-fixture'],model)
  const route = {provider:'visual-fixture',model:'visual-fixture',workspace_path:root}
  const factory = new WorkerSessionFactory(ctx,root,{workerPreset:'task-worker',workerModel:route})
  handle = await factory.create_worker({id:randomUUID(),worker:'visual-core-worker',kind:'desktop',origin:{workspace:root}},route)
  handle.agent.followup(createUserMessage({content:[{type:'text',text:'观察隔离桌面控件，点击彩色区域一次，并复查。'}],
    source:{kind:'user',taskOriginId:'test:visual-core-worker'}}))
  await handle.agent.whenIdle()
  assert.equal(model.receipts.length,3)
  console.log(JSON.stringify({phase:'core-verified',sessionId:handle.agent.id,workerPid:process.pid}))
} finally {
  await handle?.dispose()
  await ctx.fiber.dispose()
}
