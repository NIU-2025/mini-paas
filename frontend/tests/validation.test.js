import test from 'node:test'
import assert from 'node:assert/strict'
import { validUsername, validPassword, validCode } from '../src/utils/validation.js'

test('username follows DNS labels and blocks reserved names', () => {
  for (const value of ['', 'ALICE', '-alice', 'alice_', 'kube-system', 'a'.repeat(64)]) assert.equal(validUsername(value), false)
  assert.equal(validUsername('alice-1'), true)
})
test('password and verification code boundaries', () => {
  assert.equal(validPassword('        '), false)
  assert.equal(validPassword('12345678'), true)
  assert.equal(validPassword('x'.repeat(129)), false)
  assert.equal(validCode('123456'), true)
  assert.equal(validCode('12345a'), false)
})
