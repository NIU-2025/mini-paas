import test from 'node:test'
import assert from 'node:assert/strict'
import { navigationFor, pageTitle } from '../src/utils/navigation.js'

test('navigation includes only pages available to the user role', () => {
  assert.deepEqual(navigationFor(false).flatMap(group => group.items.map(item => item.to)), ['/', '/instances', '/workspace/monitoring', '/agent'])
  assert.deepEqual(navigationFor(true).flatMap(group => group.items.map(item => item.to)), ['/', '/instances', '/workspace/monitoring', '/agent', '/admin/monitoring', '/admin/users', '/admin/images', '/admin/agent'])
  assert.equal(pageTitle('/admin/users'), '用户管理')
})
