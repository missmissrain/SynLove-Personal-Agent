/** 功能：真实发布入口验证Webhook模型参数、提前拒绝及规则调度，注册参数无。
 * 实现：调用正式会话构造器及bundle，只替换模型/工作区执行器，不访问外部设备或平台。
 */
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { tmpdir } from 'node:os'
import { setImmediate } from 'node:timers/promises'
import { createRequire } from 'node:module'
import { createWebhookSession } from '../backend/packages/webhook/webhook/lib/types/session.js'
import { WebhookRuntime } from '../backend/packages/webhook/webhook/lib/index.js'

const require = createRequire(new URL('../backend/package.json', import.meta.url))
const { Context } = require('@deepseek-ai/cordis')

class WebhookModelContractFixture {
  /** 无参数；准备可观测的执行器，所有结果都经正式会话代码生成。 */
  constructor() {
    this.created = []
    this.messages = []
    this.started = 0
    this.services = {
      agentDefaultModel: { currentSelection: () => ({ provider: 'fixture-default', model: 'default-model' }) },
      permissionPresets: { resolve: () => { this.started += 1 }, set: () => {} },
      agentPresets: { resolve: async () => ({ id: 'fixture-preset' }), standingKeyFor: async () => {}, mount: async () => {} },
      workspaceRegistry: { create: async path => ({ path, attachSession: async () => {}, detachSession: async () => {} }) },
      sessionTitle: { rename: () => {} },
      agents: { create: async options => {
        this.created.push(options)
        return { agent: { session: { id: 'fixture-session' }, followup: value => this.messages.push(value) }, dispose: async () => {} }
      } },
    }
    this.request = { workspacePath: tmpdir(), title: '夹具会话', prompt: '只做参数验收',
      agentPreset: 'fixture-preset', permissionPreset: 'fixture-permission' }
    this.delivery = { kind: 'fixture', source: 'fixture-source', deliveryId: 'fixture-delivery', receivedAt: Date.now() }
  }

  /** model为待验参数；执行正式会话入口，返回收集到的构造选项。 */
  async create_session(model) {
    await createWebhookSession(this.services, this.delivery, 'fixture-rule',
      { ...this.request, ...(model === undefined ? {} : { model }) }, new AbortController().signal)
    return this.created.at(-1)
  }
}

test('会话发布模块保留显式数字与缺省模型，非法maxTokens在任何执行前拒绝', async () => {
  const fixture = new WebhookModelContractFixture()
  assert.deepEqual((await fixture.create_session()).agentOptions,
    { provider: 'fixture-default', model: 'default-model' })
  assert.deepEqual((await fixture.create_session({ provider: 'p', model: 'm', maxTokens: 256 })).agentOptions,
    { provider: 'p', model: 'm', maxTokens: 256 })
  assert.deepEqual((await fixture.create_session({ provider: 'p', model: 'm' })).agentOptions, { provider: 'p', model: 'm' })
  for (const maxTokens of [0, -1, true, null, '256', Number.MAX_SAFE_INTEGER + 1]) {
    const bad = new WebhookModelContractFixture()
    await assert.rejects(bad.create_session({ provider: 'p', model: 'm', maxTokens }), /positive safe integer/)
    assert.equal(bad.started, 0)
    assert.equal(bad.created.length, 0)
  }
})

test('实际Webhook bundle规则调度传递同一已校验模型参数', async () => {
  const fixture = new WebhookModelContractFixture()
  const ctx = new Context()
  for (const [name, api] of Object.entries(fixture.services)) ctx.provide(name, api)
  const runtime = new WebhookRuntime(ctx)
  const dispose = runtime.register({ id: 'fixture-rule', kind: 'fixture', run: () => ({ ...fixture.request,
    model: { provider: 'p', model: 'm', maxTokens: 512 } }) })
  try {
    runtime.dispatch(fixture.delivery)
    const deadline = Date.now() + 3000
    while (!fixture.messages.length && Date.now() < deadline) await setImmediate()
    assert.equal(fixture.messages.length, 1)
    assert.deepEqual(fixture.created[0].agentOptions, { provider: 'p', model: 'm', maxTokens: 512 })
  } finally {
    await dispose()
    await ctx.fiber.dispose()
  }
})
