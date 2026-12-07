/** 自迭代GUI回归：真实HTTP替身验证只读投影、单次提交及失败不本地回退。 */
import test from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { SelfIterationStore } from '../console/SelfIterationStore.mjs'

test('GUI只向所属服务读取控件或提交设置，不读取配置和操作系统任务', async t => {
  const calls=[]
  const server=createServer(async (req,res)=>{
    const chunks=[]; for await(const part of req) chunks.push(part)
    const body=Buffer.concat(chunks).toString()
    calls.push({method:req.method,path:req.url,body:body?JSON.parse(body):null})
    assert.equal(req.headers.authorization,'Bearer fixture')
    res.setHeader('Content-Type','application/json')
    res.end(JSON.stringify(req.method==='GET'?{ok:true,value:[{key:'iteration.enabled',value:false}]}:{ok:true}))
  })
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
  t.after(()=>{server.closeAllConnections();server.close()})
  const store=new SelfIterationStore(()=>({cfg:{baseURL:`http://127.0.0.1:${server.address().port}/v1`},key:'fixture'}))
  assert.deepEqual(await store.list_controls(),[{key:'iteration.enabled',value:false}])
  assert.equal((await store.save_setting('skillHour','04:00')).ok,true)
  assert.deepEqual(calls,[{method:'GET',path:'/v1/settings',body:null},
    {method:'POST',path:'/v1/settings',body:{key:'skillHour',value:'04:00'}}])
})

test('服务离线或禁用显式失败，不尝试文件或系统任务回退',async()=>{
  const store=new SelfIterationStore(()=>{throw Error('业务服务未启用')})
  await assert.rejects(store.list_controls(),/未启用/)
  await assert.rejects(store.save_setting('enabled','1'),/未启用/)
})
