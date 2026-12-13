/** 功能：从Core、微信和QQ真实源码生成发布类型，清除退役模块声明，避免消费者读取旧API。
 * 实现：使用显式TypeScript编译器，成功生成完整声明后备份并发布；不修改运行JS或生产配置。
 * 注册参数：--typescript为编译器模块文件；--silk-types为可选解码依赖的真实声明路径。
 */
import { createRequire } from 'node:module'
import { readFileSync, writeFileSync, mkdirSync, readdirSync, copyFileSync, unlinkSync, existsSync } from 'node:fs'
import { dirname, join, resolve, relative, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

export class BuildHarnessDeclarations {
  /** root为开发根，compiler/silk为真实工具依赖路径；声明只生成到本根runtime，再发布到所属包。 */
  constructor(root, compiler, silk) {
    this.root = resolve(root)
    this.ts = createRequire(import.meta.url)(resolve(compiler))
    this.silk = resolve(silk)
    this.packages = ['backend/packages/webhook/webhook-weixin', 'backend/packages/webhook/webhook-qq',
      'backend/packages/core/synlove-core'].map(path => join(this.root, path))
    this.out = join(this.root, 'runtime/HarnessDeclarations')
  }

  /** folder为受控构建目录；枚举声明及其映射，其他产物不参与复制或清理。 */
  declaration_files(folder) {
    if (!existsSync(folder)) return []
    return readdirSync(folder, { withFileTypes: true }).flatMap(item => {
      const path = join(folder, item.name)
      return item.isDirectory() ? this.declaration_files(path) : /\.d\.ts(?:\.map)?$/.test(item.name) ? [path] : []
    })
  }

  /** 无参数；全部诊断通过才发布，原声明逐文件备份，源码及运行产物保持原样。 */
  run_build() {
    const ts = this.ts
    const program = ts.createProgram(this.packages.map(pkg => join(pkg, 'src/index.ts')), {
      declaration: true, emitDeclarationOnly: true, noEmitOnError: true,
      skipLibCheck: true, allowImportingTsExtensions: true,
      target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.NodeNext,
      moduleResolution: ts.ModuleResolutionKind.NodeNext,
      rootDir: this.root, outDir: this.out, baseUrl: this.root,
      types: ['node'], typeRoots: [join(this.root, 'backend/node_modules/@types')],
      paths: { 'silk-wasm': [this.silk],
        '@deepseek-ai/dsh-webhook-weixin': [join(this.packages[0], 'src/index.ts')],
        '@deepseek-ai/dsh-webhook-qq': [join(this.packages[1], 'src/index.ts')] },
    })
    const errors = ts.getPreEmitDiagnostics(program)
    if (errors.length) throw new Error(ts.formatDiagnosticsWithColorAndContext(errors, {
      getCanonicalFileName: path => path, getCurrentDirectory: () => this.root, getNewLine: () => '\n',
    }))
    const emitted_files = []
    const emitted = program.emit(undefined, (file, data) => {
      mkdirSync(dirname(file), { recursive: true })
      writeFileSync(file, data)
      emitted_files.push(resolve(file))
    })
    if (emitted.emitSkipped || emitted.diagnostics.length) throw new Error('类型声明生成失败，未发布')
    const backup = join(this.root, '备份', `HarnessDeclarationsv1.0-${Date.now()}`)
    const plans = this.packages.map(pkg => {
      const generated = join(this.out, relative(this.root, pkg), 'src')
      const target = join(pkg, 'lib/types')
      const files = emitted_files.filter(path => path.startsWith(generated + sep) && path.endsWith('.d.ts'))
      if (!files.length) throw new Error('未生成包声明，禁止清理发布目录：' + relative(this.root, pkg))
      return { pkg, generated, target, files, before: this.declaration_files(target) }
    })
    mkdirSync(backup, { recursive: true })
    for (const plan of plans) for (const path of plan.before) {
      const file = join(backup, relative(this.root, path))
      mkdirSync(dirname(file), { recursive: true }); copyFileSync(path, file)
    }
    writeFileSync(join(backup, '版本记录.json'), JSON.stringify({ version: '1.0',
      files: plans.flatMap(plan => plan.before.map(path => relative(this.root, path))) }, null, 2))
    writeFileSync(join(backup, '说明.md'), 'Core、微信和QQ构建前声明备份；按工程相对路径恢复，不涉及运行数据。\n')
    let count = 0, removed = 0
    for (const plan of plans) {
      const retained = new Set()
      for (const path of plan.files) {
        const file = join(plan.target, relative(plan.generated, path))
        const source = join(plan.pkg, 'src', relative(plan.generated, path).replace(/\.d\.ts$/, '.ts'))
        retained.add(file); mkdirSync(dirname(file), { recursive: true })
        writeFileSync(file, this.relocate_imports(readFileSync(path, 'utf8'), source, file))
        count++
      }
      for (const path of plan.before) if (!retained.has(path)) { unlinkSync(path); removed++ }
    }
    return { ok: true, declarations: count, removed, packages: plans.length }
  }

  /** text/source/target为声明及源目标路径；相对引用按实际目录重算，跨包引用指向对应发布声明。 */
  relocate_imports(text, source, target) {
    return text.replace(/(['"])(\.\.?\/[^'"\n]+)\1/g, (_all, quote, spec) => {
      let original = resolve(dirname(source), spec)
      for (const pkg of this.packages) {
        const src = join(pkg, 'src') + sep
        if (original.startsWith(src)) {
          original = join(pkg, 'lib/types', relative(join(pkg, 'src'), original)); break
        }
      }
      let value = relative(dirname(target), original).replaceAll('\\', '/')
      if (!value.startsWith('.')) value = './' + value
      return quote + value + quote
    })
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2)
  const compiler = args[args.indexOf('--typescript') + 1]
  const silk = args[args.indexOf('--silk-types') + 1]
  if (!args.includes('--typescript') || !args.includes('--silk-types') || !compiler || !silk)
    throw new Error('必须显式提供--typescript及--silk-types真实依赖路径')
  console.log(JSON.stringify(new BuildHarnessDeclarations(dirname(dirname(fileURLToPath(import.meta.url))), compiler, silk).run_build()))
}
