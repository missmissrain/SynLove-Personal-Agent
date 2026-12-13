/**
 * 增量编译连接器：使用现有 Node 内置 TypeScript 转换，不安装依赖。
 * 参数：子包名默认微信与QQ；--file=相对路径后缀可定点构建。保留现有类型声明。
 */
import { stripTypeScriptTypes } from 'node:module'
import { readdirSync, readFileSync, mkdirSync, writeFileSync, rmSync } from 'node:fs'
import { dirname, join, relative, resolve, isAbsolute } from 'node:path'
import { fileURLToPath } from 'node:url'

class BuildWebhook {
  /** source/target/spec为真实源、发布目录与相对引用；跨包一律指向唯一发布模块。 */
  relocate_import(source, target, spec) {
    const root = dirname(dirname(fileURLToPath(import.meta.url)))
    let path = resolve(source, spec)
    for (const pkg of ['core/synlove-core', 'webhook/webhook-weixin', 'webhook/webhook-qq']) {
      const base = join(root, 'backend/packages', pkg)
      const src = join(base, 'src')
      const rel = relative(src, path)
      if (rel && rel !== '..' && !rel.startsWith('..' + '/') && !rel.startsWith('..' + '\\') && !isAbsolute(rel)) {
        path = join(base, 'lib/types', rel)
        break
      }
    }
    let output = relative(target, path).replaceAll('\\', '/')
    if (!output.startsWith('.')) output = './' + output
    return output
  }
  /** name 为 webhook 内已存在包名；只转换该包 src 内的 TypeScript 文件。 */
  build_package(name) {
    if (!['webhook-weixin','webhook-qq','tool-opencode','tool-codex','synlove-core'].includes(name)) throw Error('未知构建包')
    const root = join(dirname(dirname(fileURLToPath(import.meta.url))),
      name === 'synlove-core' ? 'backend/packages/core' : 'backend/packages/webhook', name)
    this.build_tree(join(root, 'src'), join(root, 'lib/types'))
    writeFileSync(join(root, 'lib/index.js'), "export * from './types/index.js'\n")
    console.log(`已构建 ${name}`)
  }
  /** source、target 为源与产物目录；递归镜像转换，输出导入统一指向 .js。 */
  build_tree(source, target) {
    mkdirSync(target, { recursive: true })
    for (const item of readdirSync(source, { withFileTypes: true })) {
      if (item.isDirectory()) this.build_tree(join(source,item.name), join(target,item.name))
      else if (item.name.endsWith('.ts') && !item.name.endsWith('.d.ts')) {
        const selected = process.argv.slice(2).filter(arg => arg.startsWith('--file=')).map(arg => arg.slice(7))
        if (selected.length && !selected.some(file => join(source,item.name).replaceAll('\\','/').endsWith('/' + file))) continue
        const code = stripTypeScriptTypes(readFileSync(join(source,item.name), 'utf8'), { mode:'transform' })
          .replace(/(['"])([^'"\n]+)\.(ts|cjs|mjs|js)\1/g, (_all, quote, path, extension) => {
            const ext = extension === 'ts' ? 'js' : extension
            const output = /^\.\.?\//.test(path)
              ? this.relocate_import(source, target, path + '.' + ext) : path + '.' + ext
            return quote + output + quote
          })
        const output = join(target,item.name.replace(/\.ts$/,'.js'))
        writeFileSync(output,
          (source === target ? '// 功能：公共内核运行产物；由同名TypeScript源码生成。\n' : '') + code)
        // 本构建器不生成source map，旧映射包含退役源码，必须随对应JS重建一起清退。
        rmSync(output + '.map', { force: true })
      }
    }
  }
}
const builder = new BuildWebhook()
const transport = join(dirname(dirname(fileURLToPath(import.meta.url))), 'kernel/transport')
builder.build_tree(transport, transport)
const registry = join(dirname(dirname(fileURLToPath(import.meta.url))), 'kernel/registry')
builder.build_tree(registry, registry)
const channels = join(dirname(dirname(fileURLToPath(import.meta.url))), 'kernel/channels')
builder.build_tree(channels, channels)
// 软件定位器保持独立模块，不覆盖上游native-command现有打包产物。
const shared = join(dirname(dirname(fileURLToPath(import.meta.url))), 'backend/packages/util/native-command')
builder.build_tree(join(shared, 'src'), join(shared, 'lib/types'))
const names=process.argv.slice(2).filter(name=>!name.startsWith('--'))
for (const name of names.length ? names : ['webhook-weixin','webhook-qq','synlove-core'])
  builder.build_package(name)
