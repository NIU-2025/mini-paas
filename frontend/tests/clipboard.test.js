import test from 'node:test'
import assert from 'node:assert/strict'
import { copyText } from '../src/utils/clipboard.js'

function legacyDocument(result = true) {
  const state = { copied: null, removed: false, restored: false }
  const dialog = { appendChild(element) { state.element = element } }
  const focused = { closest: () => dialog, focus() { state.restored = true } }
  const doc = {
    activeElement: focused,
    body: { appendChild() { throw new Error('dialog focus trap must be respected') } },
    createElement() {
      return { style: {}, setAttribute() {}, focus() {}, select() {}, remove() { state.removed = true } }
    },
    execCommand(command) {
      assert.equal(command, 'copy')
      state.copied = state.element.value
      return result
    },
  }
  return { doc, state }
}

test('uses the clipboard API when available', async () => {
  let copied
  await copyText('ssh -p 30945 developer@192.168.100.10', {
    navigator: { clipboard: { async writeText(value) { copied = value } } },
    document: null,
  })
  assert.equal(copied, 'ssh -p 30945 developer@192.168.100.10')
})

test('copies inside the dialog when clipboard API is unavailable on HTTP', async () => {
  const { doc, state } = legacyDocument()
  await copyText('secret value', { navigator: {}, document: doc })
  assert.equal(state.copied, 'secret value')
  assert.equal(state.removed, true)
  assert.equal(state.restored, true)
})

test('reports failure and removes temporary text when browser refuses copy', async () => {
  const { doc, state } = legacyDocument(false)
  await assert.rejects(copyText('secret value', { navigator: {}, document: doc }))
  assert.equal(state.removed, true)
  assert.equal(state.restored, true)
})

test('falls back when the clipboard API rejects the request', async () => {
  const { doc, state } = legacyDocument()
  await copyText('ssh command', { navigator: { clipboard: { async writeText() { throw new Error('denied') } } }, document: doc })
  assert.equal(state.copied, 'ssh command')
  assert.equal(state.removed, true)
})
