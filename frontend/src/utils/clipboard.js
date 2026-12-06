export async function copyText(value, browser = globalThis) {
  if (browser.navigator?.clipboard?.writeText) {
    try {
      await browser.navigator.clipboard.writeText(value)
      return
    } catch {
      // A browser may expose the API while denying clipboard access.
    }
  }

  const doc = browser.document
  if (!doc?.body || typeof doc.execCommand !== 'function') throw new Error('Clipboard unavailable')
  const previousFocus = doc.activeElement
  const input = doc.createElement('textarea')
  input.value = value
  input.setAttribute('readonly', '')
  input.style.position = 'fixed'
  input.style.opacity = '0'
  const container = previousFocus?.closest?.('[role="dialog"]') || doc.body
  try {
    container.appendChild(input)
    input.focus()
    input.select()
    if (!doc.execCommand('copy')) throw new Error('Copy rejected')
  } finally {
    input.value = ''
    input.remove()
    previousFocus?.focus?.()
  }
}
