import test from 'node:test'
import assert from 'node:assert/strict'
import { createPinia, setActivePinia } from 'pinia'
import { useLayoutStore } from '../src/stores/layout.js'

test('sidebar follows viewport until the user saves a preference', () => {
  const previousWindow = globalThis.window
  const previousStorage = globalThis.localStorage
  let saved = null
  globalThis.localStorage = {
    getItem: () => saved,
    setItem: (_, value) => { saved = value },
  }
  globalThis.window = {
    innerWidth: 1440,
    matchMedia: query => ({
      matches: query.includes('min-width')
        ? globalThis.window.innerWidth >= 768 && globalThis.window.innerWidth <= 1199
        : globalThis.window.innerWidth <= 1199,
    }),
  }
  try {
    setActivePinia(createPinia())
    const layout = useLayoutStore()
    assert.equal(layout.collapsed, false)
    window.innerWidth = 1024
    layout.syncViewport()
    assert.equal(layout.collapsed, true)
    window.innerWidth = 1440
    layout.syncViewport()
    assert.equal(layout.collapsed, false)
    layout.toggle()
    assert.equal(saved, 'collapsed')
    window.innerWidth = 1024
    layout.syncViewport()
    window.innerWidth = 1440
    layout.syncViewport()
    assert.equal(layout.collapsed, true)
  } finally {
    globalThis.window = previousWindow
    globalThis.localStorage = previousStorage
  }
})
