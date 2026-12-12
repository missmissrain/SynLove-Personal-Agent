/** 功能：从微信连接器真实源码生成发布类型，清除退役模块声明，避免QQ消费者读取旧API。
 * 实现：使用显式TypeScript编译器，成功生成完整声明后备份并发布；不修改运行JS或生产配置。
 * 注册参数：--typescript为编译器模块文件；--silk-types为可选解码依赖的真实声明路径。
 */
import { createRequire } from 'node:module'
import { readFileSync, writeFileSync, mkdirSync, readdirSync, copyFileSync, unlinkSync } from 'node:fs'
import { dirname, join, resolve, relative, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

export class BuildHarnessDeclarations {
  /** root为开发根，compiler/silk为真实工具依赖路径；声明只生成到本根runtime，再发布到所属包。 */
  constructor(root, compiler, silk) {
    this.root = resolve(root)
    this.ts = createRequire(import.meta.url)(resolve(compiler))
    this.silk = resolve(silk)
    this.pkg = join(this.root, 'backend/packages/webhook/webhook-weixin')
    this.out = join(this.root, 'runtime/HarnessDeclarations')
  }

  /** folder为受控构建目录；枚举声明及其映射，其他产物不参与复制或清理。 */
  declaration_files(folder) {
    return readdirSync(folder, { withFileTypes: true }).flatMap(item => {
      const path = join(folder, item.name)
      return item.isDirectory() ? this.declaration_files(path) : /\.d\.ts(?:\.map)?$/.test(item.name) ? [path] : []
    })
  }

  /** 无参数；全部诊断通过才发布，原声明逐文件备份，源码及运行产物保持原样。 */
  run_build() {
    const ts = this.ts
    const program = ts.createProgram([join(this.pkg, 'src/index.ts')], {
      declaration: true, emitDeclarationOnly: true, noEmitOnError: true,
      skipLibCheck: true, allowImportingTsExtensions: true,
      target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.NodeNext,
      moduleResolution: ts.ModuleResolutionKind.NodeNext,
      rootDir: this.root, outDir: this.out, baseUrl: this.root,
      types: ['node'], typeRoots: [join(this.root, 'backend/node_modules/@types')],
      paths: { 'silk-wasm': [this.silk] },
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
    const generated = join(this.out, relative(this.root, this.pkg), 'src')
    const target = join(this.pkg, 'lib/types')
    const backup = join(this.root, '备份', `HarnessDeclarationsv1.0-${Date.now()}`)
    const before = this.declaration_files(target)
    for (const path of before) {
      const file = join(backup, relative(target, path))
      mkdirSync(dirname(file), { recursive: true })
      copyFileSync(path, file)
    }
    writeFileSync(join(backup, '版本记录.json'), JSON.stringify({ version: '1.0', files: before.map(path => relative(target, path)) }, null, 2))
    writeFileSync(join(backup, '说明.md'), '构建前发布声明备份；只恢复至微信包lib/types，不涉及运行数据。\n')
    const files = emitted_files.filter(path => path.startsWith(generated + sep) && path.endsWith('.d.ts'))
    if (!files.length) throw new Error('未生成本包声明，禁止清理原发布目录')
    const retained = new Set()
    for (const path of files) {
      const file = join(target, relative(generated, path))
      retained.add(file)
      mkdirSync(dirname(file), { recursive: true })
      // lib/types比src多一层，共享内核引用相应上移；本包声明引用保留TypeScript扩展兼容。
      writeFileSync(file, readFileSync(path, 'utf8').replaceAll('../../../../../../kernel/', '../../../../../../../kernel/'))
    }
    for (const path of before) if (!retained.has(path)) unlinkSync(path)
    return { ok: true, declarations: files.length, removed: before.filter(path => !retained.has(path)).length }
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
