/** 功能：验证公共 Node 进程接口的真实文本输出、参数传递与超时错误。注册参数无。 */
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { NodeProcessManager } from '../kernel/process/NodeProcessManager.mjs'

test('进程参数原样传入并保留 UTF-8 输出', () => {
  const value = '中文 空格 & literal'
  const output = NodeProcessManager.exec_file(process.execPath,
    ['-e', 'process.stdout.write(process.argv[1])', value], { encoding: 'utf8', timeout: 10000 })
  assert.equal(output, value)
})

test('超时终止自建测试进程并保留错误类型', () => {
  assert.throws(() => NodeProcessManager.exec_file(process.execPath,
    ['-e', 'setInterval(() => {}, 1000)'], { encoding: 'utf8', timeout: 100 }),
  error => error.code === 'ETIMEDOUT')
})
