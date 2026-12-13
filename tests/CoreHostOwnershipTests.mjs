/** 功能：验证Core源码和发布包中的唯一宿主身份、真实平台装配和任务目录所有权。
 * 实现：构造正式微信/QQ适配器但不启动网络effect；临时任务库与本机MCP均显式回收。
 * 注册参数：Node>=24，--experimental-transform-types；不读私有配置、不发送消息。
 */
import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, mkdirSync, writeFileSync, existsSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

for (const mode of ['src', 'lib/types']) {
  test(`${mode}：微信QQ复用Core唯一宿主且微信旧出口退役`, async t => {
    const previous = {}
    for (const name of ['FACTS', 'PLUGINS', 'CHANNELS', 'MODELHUB', 'CORE']) {
      for (const suffix of ['BASE_URL', 'API_KEY']) {
        const key = `SYNLOVE_${name}_${suffix}`
        previous[key] = process.env[key]
        process.env[key] = suffix === 'BASE_URL' ? 'http://127.0.0.1:1/v1' : 'fixture'
      }
    }
    t.after(() => {
      for (const [key, value] of Object.entries(previous)) {
        if (value === undefined) delete process.env[key]
        else process.env[key] = value
      }
    })
    const ext = mode === 'src' ? 'ts' : 'js'
    const base = `../backend/packages/core/synlove-core/${mode}`
    const { HarnessSessionHost } = await import(`${base}/session/HarnessSessionHost.${ext}`)
    const { WeixinConnector } = await import(`../backend/packages/webhook/webhook-weixin/${mode}/runtime/weixinConnector.${ext}`)
    const qq = await import(`../backend/packages/webhook/webhook-qq/${mode}/index.${ext}`)
    const wx = await import(`../backend/packages/webhook/webhook-weixin/${mode}/index.${ext}`)
    const core = await import(`${base}/index.${ext}`)
    assert.equal(core.HarnessSessionHost, HarnessSessionHost)
    for (const key of ['HarnessSessionHost', 'TaskRuntime', 'MemoryRemoteClient', 'get_shared_memory'])
      assert.equal(key in wx, false, `${key}不能继续由微信包兼容导出`)
    const root = mkdtempSync(join(tmpdir(), 'synlove-core-owner-'))
    const effects = []
    const ctx = { effect: fn => { effects.push(fn) }, get: () => ({}), on: () => () => {} }
    const options = { workspace_path: root, provider: 'fixture', model: 'fixture' }
    const original = HarnessSessionHost.for_context
    const seen = []
    HarnessSessionHost.for_context = function (scope, config) {
      const host = original.call(this, scope, config)
      seen.push(host)
      return host
    }
    try {
      const host = HarnessSessionHost.for_context(ctx, options)
      const connector = new WeixinConnector(ctx, { ...options, token: 'a'.repeat(64), base_url: 'http://127.0.0.1:1/v1/connectors' })
      qq.apply(ctx, { ...options, app_id: 'fixture', client_secret: 'synlove-channel-proxy', base_url: 'http://127.0.0.1:1/v1/connectors' })
      assert.equal(connector.host, host)
      assert.equal(seen.length, 3, '两个正式平台必须经过同一个Core类的静态入口')
      assert.ok(seen.every(item => item === host))
      assert.equal(existsSync(join(root, 'runtime')), false, '纯装配不能创建平台或任务库')
      await host.dispose_agents()
    } finally {
      HarnessSessionHost.for_context = original
      rmSync(root, { recursive: true, force: true })
    }
  })

  test(`${mode}：任务根目录服从Core且关闭后同作用域可重新装配`, async () => {
    const ext = mode === 'src' ? 'ts' : 'js'
    const { TaskRuntime } = await import(`../backend/packages/core/synlove-core/${mode}/agentTasks/TaskRuntime.${ext}`)
    const root = mkdtempSync(join(tmpdir(), 'synlove-core-tasks-'))
    const wrong = join(root, 'wrong')
    mkdirSync(join(root, 'config'))
    mkdirSync(join(wrong, 'config'), { recursive: true })
    writeFileSync(join(root, 'config/agentTaskConfig.json'), JSON.stringify({ enabled: true }))
    writeFileSync(join(wrong, 'config/agentTaskConfig.json'), '{invalid')
    const previous = process.env.DSH_WEIXIN_WORKSPACE
    process.env.DSH_WEIXIN_WORKSPACE = wrong
    const effects = []
    const ctx = { effect: fn => { effects.push(fn) } }
    let first, second
    try {
      first = TaskRuntime.for_host(ctx, { workspace_path: root })
      await first.ready
      assert.equal(TaskRuntime.for_host(ctx, { workspace_path: root }), first)
      assert.ok(existsSync(join(root, 'runtime/agentTasks/taskStore.sqlite')))
      assert.equal(existsSync(join(wrong, 'runtime')), false)
      await effects[0]()()
      second = TaskRuntime.for_host(ctx, { workspace_path: root })
      await second.ready
      assert.notEqual(second, first)
      assert.throws(() => TaskRuntime.for_host(ctx, {}), /缺少工作目录/)
    } finally {
      await first?.close_runtime()
      await second?.close_runtime()
      if (previous === undefined) delete process.env.DSH_WEIXIN_WORKSPACE
      else process.env.DSH_WEIXIN_WORKSPACE = previous
      rmSync(root, { recursive: true, force: true })
    }
  })
}
