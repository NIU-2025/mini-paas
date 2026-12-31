import test from 'node:test'
import assert from 'node:assert/strict'
import { navigationFor, pageTitle } from '../src/utils/navigation.js'

test('navigation includes only pages available to the user role', () => {
  const workspace = ['/', '/instances', '/workspace/monitoring', '/agent', '/knowledge', '/model-services']
  assert.deepEqual(navigationFor(false).flatMap(group => group.items.map(item => item.to)), [...workspace, '/agent/monitoring'])
  assert.equal(pageTitle('/agent/monitoring'), '助手监控')
  assert.deepEqual(navigationFor(true).flatMap(group => group.items.map(item => item.to)), [...workspace, '/admin/monitoring', '/admin/workloads', '/admin/controllers', '/admin/users', '/admin/images', '/admin/agent', '/admin/logs', '/admin/tools'])
  assert.equal(pageTitle('/admin/tools'), '工具管理')
  assert.equal(pageTitle('/admin/workloads'), '工作负载监控')
  assert.equal(pageTitle('/knowledge'), '知识库')
  assert.equal(pageTitle('/admin/users'), '用户管理')
})
