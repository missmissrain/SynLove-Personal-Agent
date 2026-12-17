/**
 * 后台业务工具装配：为全部执行任务挂载固定远控与业务MCP，不按任务类别裁剪。
 * 参数root为生产根目录；解释器默认本项目.venv，SYNLOVE_WORKER_PYTHON可显式覆盖。
 */
import { existsSync } from 'node:fs'
import { join, resolve } from 'node:path'
import * as McpClient from '@deepseek-ai/dsh-mcp-client'
import { probe } from '../diagnostics/Probe.ts'

export class WorkerServiceTools {
  /** root为所属个人实例目录；不使用模型或任务文本指定连接端点。 */
  constructor(private root: string) {}

  /** 无参数；优先使用插件服务桥，兼容生产统一 ServiceMcpBridge。 */
  private bridge_path(): string {
    const plugin = join(this.root, 'pluginService/service/PluginMcpBridge.py')
    if (existsSync(plugin)) return plugin
    const service = join(this.root, 'microServices/ServiceMcpBridge.py')
    return existsSync(service) ? service : plugin
  }

  /** 无参数；插件统一通过公共 MCP 桥装配，桌面配置由 windows 插件持有。 */
  plugin_specs(): Array<[string, string, string[], number]> {
    const bridge = this.bridge_path()
    return [
      ['windows', bridge, ['windows'], 360000],
      ['reminders', bridge, ['reminders'], 180000],
      ['digest', bridge, ['digest'], 1200000],
      ['video-digest', bridge, ['video'], 3600000],
      ['web-collection', bridge, ['crawler'], 1200000],
    ]
  }

  /** 无参数；只传递终端私有配置路径，解析和验证由终端 MCP 自己执行。 */
  service_specs(): Array<[string, string, string[], number]> {
    const bridge = join(this.root, 'config', 'terminalConnection.json')
    if (!existsSync(bridge)) throw Error('终端桥接配置不存在，拒绝使用旧远控回退')
    const remote = resolve(this.root, 'terminalService/tools/TerminalMcp.py')
    const args = ['--config', bridge]
    return [
      ['remote-cmd', remote, args, 360000],
      ...this.plugin_specs(),
    ]
  }

  /** child 为会话上下文，only 为可选插件白名单；返回本轮成功挂载的 MCP 数量。 */
  async mount_tools(child: any, only?: string[]): Promise<number> {
    // 仅正式安装有桥接入口；隔离测试可以仅提供任务运行器，不要求整套生产目录。
    const terminal = existsSync(join(this.root, 'config', 'terminalConnection.json'))
    const plugins = existsSync(this.bridge_path())
    if (only ? !plugins : !terminal && !plugins) return 0
    const python = process.env.SYNLOVE_WORKER_PYTHON ||
      join(this.root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
    if (!existsSync(python)) {
      if (only) return 0
      throw Error('后台MCP解释器不存在，请配置SYNLOVE_WORKER_PYTHON')
    }
    const specs = only ? this.plugin_specs().filter(([name]) => only.includes(name))
      : terminal ? this.service_specs() : this.plugin_specs()
    let count = 0
    const unavailable: string[] = []
    for (const [name, file, args, timeout] of specs) {
      try {
        if (!existsSync(file)) throw Error('业务MCP入口不存在')
        await McpClient.apply(child, {
          transport: 'stdio', serverName: name, command: python,
          args: [file, ...args],
          env: { PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8',
            PYTHONPATH: this.root,
            SYNLOVE_SERVICE_CONFIG: process.env.SYNLOVE_SERVICE_CONFIG || join(this.root, 'config', 'serviceConfig.json') },
          registerResources: false, failOnStartupError: true, toolCallTimeoutMs: timeout,
        } as any)
        count++
        if (name === 'windows') child.systemPrompt.section({
          name: 'synlove:desktop-target', order: 91,
          text: '若本轮已挂载windows_tools和windows_call，先列出当前桌面能力，再操作本实例所在电脑的已登录Windows桌面；先查看界面，操作后复查。缺少这两个工具时如实报告不可用。其他设备使用明确授权的终端工具。',
        })
      } catch (error) {
        // 单个可选业务离线不能阻止独立远控；明确告知执行者缺失能力，不回退其他设备。
        unavailable.push(name)
        const detail = error instanceof Error ? error.message.slice(0, 240) : String(error).slice(0, 240)
        console.error(`[WorkerServiceTools] MCP装配失败 service=${name} entry=${file} error=${detail}`)
        probe('worker-mcp', 'attach.failed', { service: name, entry: file, error: detail })
      }
    }
    if (unavailable.length) child.systemPrompt.section({
      name: 'synlove:unavailable-services', order: 90,
      text: `本轮未能连接这些业务MCP：${unavailable.join('、')}。如任务依赖它们，应如实报告不可用，不得声称执行成功或自行启动替代服务。`,
    })
    return count
  }
}
