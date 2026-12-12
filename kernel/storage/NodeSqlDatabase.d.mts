/**
 * 功能：声明共享 Node SQLite 连接工厂的 TypeScript 类型。
 * 实现：对应 NodeSqlDatabase.mjs 的唯一连接创建入口；不创建第二份实现。
 * 注册参数：path 为数据库路径，options 为 Node DatabaseSync 选项，默认可写。
 */
import type { DatabaseSync } from 'node:sqlite'

export declare class NodeSqlDatabase {
  /** path 为数据库路径，options 为连接参数；返回由调用仓储持有的连接。 */
  static open(path: string, options?: Record<string, unknown>): DatabaseSync
}
