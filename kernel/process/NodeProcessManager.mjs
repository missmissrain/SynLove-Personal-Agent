/**
 * 功能：Node 调用方的公共同步进程执行接口。
 * 实现：执行显式文件与参数，关闭 shell 解释和 Windows 窗口，保留原生错误及标准输出。
 * 注册参数：file 为可执行文件，args 为参数列表，options 为 Node 执行选项，默认超时 20 秒。
 */
import { execFileSync } from 'node:child_process'

export class NodeProcessManager {
  /** file/args 为程序与参数，options 为编码和超时等选项，返回标准输出并传播执行失败。 */
  static exec_file(file, args, options = {}) {
    return execFileSync(file, args, { timeout: 20000, ...options, windowsHide: true, shell: false })
  }
}
