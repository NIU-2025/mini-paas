import test from 'node:test'
import assert from 'node:assert/strict'
import { createStorageSamplingQueue, storageSampleKey, storageSampleTarget } from '../src/utils/storage-sampling.js'

test('only verified bindings are sampled and queued requests are bounded and deduplicated', async () => {
  assert.equal(storageSampleTarget('pvc',{name:'x',namespace:'ns',uid:'u',bound_verified:false}),null)
  assert.equal(storageSampleTarget('pv',{claim_namespace:'ns',claim_name:'x'}),null)
  assert.deepEqual(storageSampleTarget('pv',{claim_namespace:'ns',claim_name:'x',claim_uid:'u'}),{namespace:'ns',name:'x',uid:'u'})
  const started=[], completed=[], releases=[]
  const queue=createStorageSamplingQueue({concurrency:2,
    sample:target=>new Promise(resolve=>{started.push(target.name);releases.push(resolve)}),
    onStart:()=>{}, onSuccess:(key,value)=>completed.push([key,value]), onFailure:()=>assert.fail('unexpected failure')})
  const targets=['a','b','c'].map(name=>({namespace:'ns',name,uid:name}))
  for(const target of targets) assert.equal(queue.enqueue(storageSampleKey(target),target),true)
  assert.equal(queue.enqueue(storageSampleKey(targets[0]),targets[0]),false)
  await new Promise(resolve=>setImmediate(resolve))
  assert.deepEqual(started,['a','b'])
  queue.retain(new Set(targets.slice(0,2).map(storageSampleKey)))
  releases[0](42); releases[1](43)
  await new Promise(resolve=>setImmediate(resolve))
  assert.equal(completed.length,2)
  assert.deepEqual(started,['a','b'])
  queue.dispose()
})
