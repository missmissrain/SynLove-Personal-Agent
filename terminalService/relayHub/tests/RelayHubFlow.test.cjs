/**
 * 功能：验证 TerminalRelay Hub 的节点握手、真实派单、结果和鉴权闭环。
 * 实现：在系统分配的回环端口启动 Hub，用 WebSocket 假节点执行一笔任务。
 * 注册参数：无；测试使用模块自带配置模板，覆盖回环地址和临时端口。
 */
const test = require('node:test')
const assert = require('node:assert/strict')
const WebSocket = require('ws')
const { hubServer } = require('../dist/hub/hubServer')
const { load_hub_config } = require('../dist/common/configLoader')
const { decode_binary, encode_binary } = require('../dist/protocol/frames')

class RelayHubFlowTests {
  /** 参数 socket 为已连接节点；缓存后续文本帧供测试按协议顺序领取。 */
  constructor(socket) {
    this.socket = socket
    this.frames = []
    this.waiters = []
    this.binaryFrames = []
    this.binaryWaiters = []
    socket.on('message', (data, binary) => {
      if (binary) {
        const frame = decode_binary(data)
        const waiter = this.binaryWaiters.shift()
        if (waiter) waiter(frame)
        else this.binaryFrames.push(frame)
        return
      }
      const frame = JSON.parse(String(data))
      const waiter = this.waiters.shift()
      if (waiter) waiter(frame)
      else this.frames.push(frame)
    })
  }

  /** 无参数；领取下一条节点控制帧，最多等待两秒。 */
  next_frame() {
    if (this.frames.length) return Promise.resolve(this.frames.shift())
    return Promise.race([
      new Promise(resolve => this.waiters.push(resolve)),
      new Promise((_, reject) => setTimeout(() => reject(new Error('等待 Hub 帧超时')), 2000)),
    ])
  }

  /** 无参数；领取 Hub 转发给节点的下一片上行附件。 */
  next_binary() {
    if (this.binaryFrames.length) return Promise.resolve(this.binaryFrames.shift())
    return Promise.race([
      new Promise(resolve => this.binaryWaiters.push(resolve)),
      new Promise((_, reject) => setTimeout(() => reject(new Error('等待 Hub 附件超时')), 2000)),
    ])
  }

  /** 参数 base/token 为 Hub 地址和令牌；验证未授权请求、派单和结果回执。 */
  static async run(base, token) {
    const denied = await fetch(`${base}/v1/capabilities`)
    assert.equal(denied.status, 401)
    const socket = new WebSocket(base.replace('http:', 'ws:') + '/ws/node', {
      headers: { authorization: `Bearer ${token}` },
    })
    await new Promise((resolve, reject) => {
      socket.once('open', resolve)
      socket.once('error', reject)
    })
    const node = new RelayHubFlowTests(socket)
    try {
      socket.send(JSON.stringify({ type: 'hello', nodeId: 'test-node', capabilities: [
        { name: 'chat', concurrency: 1 },
      ] }))
      assert.equal((await node.next_frame()).type, 'hello.ok')
      const created = await fetch(`${base}/v1/tasks`, {
        method: 'POST',
        headers: { authorization: `Bearer ${token}`, 'content-type': 'application/json' },
        body: JSON.stringify({ capability: 'chat', input: { prompt: 'ping' } }),
      })
      assert.equal(created.status, 202)
      const view = await created.json()
      const task = await node.next_frame()
      assert.equal(task.type, 'task')
      assert.equal(task.taskId, view.id)
      assert.deepEqual(task.input, { prompt: 'ping' })
      socket.send(JSON.stringify({ type: 'ack', taskId: task.taskId, generation: task.generation, accepted: true }))
      socket.send(JSON.stringify({ type: 'result', taskId: task.taskId, generation: task.generation,
        ok: true, payload: { text: 'pong' } }))
      let done
      for (let attempt = 0; attempt < 20; attempt += 1) {
        const result = await fetch(`${base}/v1/tasks/${task.taskId}/result`, {
          headers: { authorization: `Bearer ${token}` },
        })
        assert.equal(result.status, 200)
        done = await result.json()
        if (done.status === 'done') break
        await new Promise(resolve => setTimeout(resolve, 25))
      }
      assert.equal(done.status, 'done')
      assert.deepEqual(done.payload, { text: 'pong' })

      const upload = Buffer.from([0, 1, 2, 13, 10, 255])
      const form = new FormData()
      form.set('capability', 'chat')
      form.set('input', JSON.stringify({ input: { prompt: '附件往返' } }))
      form.set('file', new Blob([upload], { type: 'application/octet-stream' }), 'input.bin')
      const uploaded = await fetch(`${base}/v1/tasks`, {
        method: 'POST', headers: { authorization: `Bearer ${token}` }, body: form,
      })
      assert.equal(uploaded.status, 202)
      const uploadView = await uploaded.json()
      const fileTask = await node.next_frame()
      assert.equal(fileTask.taskId, uploadView.id)
      assert.equal(fileTask.uploads.length, 1)
      socket.send(JSON.stringify({ type: 'ack', taskId: fileTask.taskId,
        generation: fileTask.generation, accepted: true }))
      const received = await node.next_binary()
      assert.equal(received.header.dir, 'up')
      assert.deepEqual(received.body, upload)
      socket.send(encode_binary({ taskId: fileTask.taskId, dir: 'down', aidx: 0,
        seq: 0, last: true, mimeType: 'application/octet-stream', kind: 'file',
        size: upload.length }, upload))
      socket.send(JSON.stringify({ type: 'result', taskId: fileTask.taskId,
        generation: fileTask.generation, ok: true, payload: { echoed: true } }))
      let fileDone
      for (let attempt = 0; attempt < 20; attempt += 1) {
        const result = await fetch(`${base}/v1/tasks/${fileTask.taskId}/result`, {
          headers: { authorization: `Bearer ${token}` },
        })
        fileDone = await result.json()
        if (fileDone.status === 'done') break
        await new Promise(resolve => setTimeout(resolve, 25))
      }
      assert.equal(fileDone.status, 'done')
      assert.equal(fileDone.attachments.length, 1)
      const downloaded = await fetch(`${base}/v1/tasks/${fileTask.taskId}/attachments/0`, {
        headers: { authorization: `Bearer ${token}` },
      })
      assert.equal(downloaded.status, 200)
      assert.deepEqual(Buffer.from(await downloaded.arrayBuffer()), upload)
    } finally {
      socket.close()
    }
  }
}

test('Hub 节点握手、任务派发和结果闭环', async () => {
  const config = load_hub_config()
  config.host = '127.0.0.1'
  config.port = 0
  config.token = 'hub-flow-test-token'
  const log = { info() {}, warn() {}, error() {}, debug() {} }
  const server = new hubServer(config, log)
  const address = await server.start(0)
  try {
    await RelayHubFlowTests.run(`http://127.0.0.1:${address.port}`, config.token)
  } finally {
    await server.stop()
  }
})
