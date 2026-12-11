/** 功能：验证控制台后台配置只保存UI偏好，业务端口与健康路径来自ServiceCatalog。 */
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../../..')

test('backendService示例不再复制四个业务端口登记', () => {
  const ui = JSON.parse(readFileSync(join(root, 'config/backendService.example.json'), 'utf8'))
  for (const name of ['reminders', 'digest', 'video', 'crawler']) assert.equal(ui.services?.[name], undefined)
})

test('ServiceCatalog是四个业务端口唯一来源', () => {
  const catalog = JSON.parse(readFileSync(join(root, 'config/serviceConfig.example.json'), 'utf8'))
  const expected = { reminders: 8791, digest: 8792, video: 8793, crawler: 8796 }
  for (const [name, port] of Object.entries(expected)) {
    const url = new URL(catalog.services[name].baseURL)
    assert.equal(Number(url.port), port)
    assert.equal(catalog.services[name].healthPath ?? '/health', '/health')
  }
})

test('ServiceCatalog也是模型服务端口唯一来源', () => {
  const catalog = JSON.parse(readFileSync(join(root, 'config/serviceConfig.example.json'), 'utf8'))
  const expected = { tts: 7862, asr: 8081, llm: 8080 }
  for (const [name, port] of Object.entries(expected)) {
    const url = new URL(catalog.services[name].baseURL)
    assert.equal(Number(url.port), port)
    assert.equal(catalog.services[name].healthPath ?? '/health', '/health')
  }
})

test('控制台保存配置不再写入模型服务端口副本', () => {
  const server = readFileSync(join(root, 'console/server.mjs'), 'utf8')
  assert.doesNotMatch(server, /body\.ports\?\./)
})

test('旧提醒和新闻端口不再进入后台扫描配置', async () => {
  const original = process.env.SYNLOVE_SERVICE_CONFIG
  process.env.SYNLOVE_SERVICE_CONFIG = join(root, 'config/serviceConfig.example.json')
  try {
    const { read_backend_service_config } = await import('../../server.mjs')
    const saved = { services: {
      reminders: { defaultPort: 8791 }, digest: { defaultPort: 8792 },
      video: { defaultPort: 8793 },
    }, resolved: { reminders: { port: 8791 }, digest: { port: 8792 } } }
    const catalog = JSON.parse(readFileSync(join(root, 'config/serviceConfig.example.json'), 'utf8'))
    const result = read_backend_service_config(saved, catalog)
    assert.deepEqual(Object.keys(result.services).sort(), ['asr', 'crawler', 'llm', 'tts', 'video'])
    assert.deepEqual(result.resolved, {})
    assert.equal(result.services.video.defaultPort, 8793)
  } finally {
    if (original === undefined) delete process.env.SYNLOVE_SERVICE_CONFIG
    else process.env.SYNLOVE_SERVICE_CONFIG = original
  }
})
