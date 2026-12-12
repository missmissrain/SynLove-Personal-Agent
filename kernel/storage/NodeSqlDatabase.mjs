/**
 * 功能：Node 事实仓储统一打开 SQLite 连接。
 * 实现：封装 node:sqlite 连接创建，实际表结构与 SQL 仍留在数据所属仓储。
 * 注册参数：path 为数据库文件；options 为 DatabaseSync 选项，默认可写。
 */
import { DatabaseSync } from 'node:sqlite'

export class NodeSqlDatabase {
  /** path 为数据库文件路径，options 为只读及超时选项；返回本仓储独占的连接。 */
  static open(path, options = {}) {
    return new DatabaseSync(path, options)
  }
}
