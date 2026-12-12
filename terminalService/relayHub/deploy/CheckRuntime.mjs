/**
 * 功能：校验终端与中继服务拥有的 Hub CommonJS 源码。
 * 实现：逐个执行 node --check，确认唯一 VPS Hub 入口及配置模板存在。
 * 注册参数：无；源码根为本模块的 dist 目录。
 */
import { readdirSync, statSync, existsSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { execFileSync } from 'node:child_process'

const root = resolve(fileURLToPath(new URL('..', import.meta.url)))
const source = join(root, 'dist')
for (const entry of ['tools/startHub.js', 'hub/hubServer.js', 'hub/relayHub.js']) {
  if (!existsSync(join(source, entry))) throw new Error(`Relay 入口缺失：${entry}`)
}
if (!existsSync(join(root, 'config/hub.json'))) throw new Error('Hub 配置模板缺失')

/** dir 为源码目录；递归返回该目录下全部可运行 JavaScript 文件。 */
function list_js(dir) {
  return readdirSync(dir).flatMap(name => {
    const path = join(dir, name)
    return statSync(path).isDirectory() ? list_js(path) : (name.endsWith('.js') ? [path] : [])
  })
}

const files = list_js(source)
for (const file of files) execFileSync(process.execPath, ['--check', file], { stdio: 'pipe' })
console.log(`Relay JavaScript 解析通过：${files.length} 个文件`)
