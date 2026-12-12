/** 功能：验证控制台后台配置只保存UI偏好，业务端口与健康路径来自ServiceCatalog。 */
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../../..')

test('backendService示例不再复制旧业务端口登记', () => {
  const ui = JSON.parse(readFileSync(join(root, 'config/backendService.example.json'), 'utf8'))
  for (const name of ['reminders', 'digest', 'video', 'crawler']) assert.equal(ui.services?.[name], undefined)
})

test('ServiceCatalog只登记统一插件服务，不再登记视频和抓取独立端口', () => {
  const catalog = JSON.parse(readFileSync(join(root, 'config/serviceConfig.example.json'), 'utf8'))
  assert.equal(new URL(catalog.services.plugins.baseURL).port, '8830')
  for (const name of ['video', 'crawler']) assert.equal(catalog.services[name], undefined)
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

test('旧提醒新闻视频抓取端口不再进入后台扫描配置', async () => {
  const original = process.env.SYNLOVE_SERVICE_CONFIG
  const coreBase = process.env.SYNLOVE_CORE_BASE_URL
  const coreWeb = process.env.SYNLOVE_CORE_WEBURL
  process.env.SYNLOVE_SERVICE_CONFIG = join(root, 'config/serviceConfig.example.json')
  process.env.SYNLOVE_CORE_BASE_URL = 'http://127.0.0.1:3083/v1'
  process.env.SYNLOVE_CORE_WEBURL = 'http://127.0.0.1:3080'
  try {
    const { read_backend_service_config } = await import('../../server.mjs')
    const saved = { services: {
      reminders: { defaultPort: 8791 }, digest: { defaultPort: 8792 },
      video: { defaultPort: 8793 },
    }, resolved: { reminders: { port: 8791 }, digest: { port: 8792 } } }
    const catalog = JSON.parse(readFileSync(join(root, 'config/serviceConfig.example.json'), 'utf8'))
    const result = read_backend_service_config(saved, catalog)
    assert.deepEqual(Object.keys(result.services).sort(), ['asr', 'llm', 'tts'])
    assert.deepEqual(result.resolved, {})
    assert.equal(result.services.video, undefined)
  } finally {
    if (original === undefined) delete process.env.SYNLOVE_SERVICE_CONFIG
    else process.env.SYNLOVE_SERVICE_CONFIG = original
    if (coreBase === undefined) delete process.env.SYNLOVE_CORE_BASE_URL
    else process.env.SYNLOVE_CORE_BASE_URL = coreBase
    if (coreWeb === undefined) delete process.env.SYNLOVE_CORE_WEBURL
    else process.env.SYNLOVE_CORE_WEBURL = coreWeb
  }
})
