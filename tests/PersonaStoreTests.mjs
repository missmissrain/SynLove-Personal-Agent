/** 功能：旧人格提示词迁移规则的保留性回归；Core 的读写由 CorePersonaApiTests 覆盖。 */
import test from 'node:test'
import assert from 'node:assert/strict'
import { SeparatePersonaPrompts } from '../tools/SeparatePersonaPrompts.mjs'

test('旧人格迁移保留性格与聊天，只删除底层操作章节，重复执行不变',()=>{
  const migration=new SeparatePersonaPrompts('unused')
  const source='你是欣爱，活泼，会认真。\n\n## 亲近、吐槽和玩笑\n保留原有语气。\n\n## 用技能\n调用 skill。\n\n## opencode 与工作区\n运行 opencode。\n\n## 回复节奏\n先听完。\n'
  const output=migration.split_text(source)
  assert.match(output,/你是欣爱，活泼，会认真/)
  assert.match(output,/保留原有语气/)
  assert.match(output,/先听完/)
  assert.doesNotMatch(output,/调用 skill|运行 opencode/)
  assert.match(output,/task_submit/)
  assert.equal(migration.split_text(output),output)
})
