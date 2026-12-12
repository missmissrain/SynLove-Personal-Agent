/** 功能：Node 公共进程执行接口类型声明，参数与原生 UTF-8 同步执行保持一致。 */
import type { ExecFileSyncOptionsWithStringEncoding } from 'node:child_process'

export declare class NodeProcessManager {
  /** file/args 为程序与参数，options 指定文本编码及执行期限。 */
  static exec_file(file: string, args: readonly string[], options: ExecFileSyncOptionsWithStringEncoding): string
}
