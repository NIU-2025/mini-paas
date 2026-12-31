import test from 'node:test'
import assert from 'node:assert/strict'
import {elapsed,metric,time,state} from '../src/views/admin/logDisplay.js'

test('日志时间只按 UTC 换算一次',()=>{
 assert.equal(time('2026-12-30T12:12:12'),time('2026-12-30T20:12:12+08:00'))
 assert.equal(elapsed(999),'999 ms')
 assert.equal(elapsed(1001),'1.001 秒')
})
test('告警样本及状态区分',()=>{
 assert.equal(metric({total:20,failed:2}),'2/20 次失败 · 10.0%')
 assert.equal(metric({total:0}),'暂无样本')
 assert.notEqual(state('never'),state('absent'))
 assert.notEqual(state('waiting'),state('firing'))
})