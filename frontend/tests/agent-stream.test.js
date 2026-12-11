import { test } from 'node:test'
import assert from 'node:assert/strict'
import { parseEventStream } from '../src/utils/agent-stream.js'

test('parses SSE messages split across UTF-8 and line boundaries', async () => {
  const bytes = new TextEncoder().encode('event: message_delta\ndata: {"content":"你好"}\n\nevent: run_completed\ndata: {"status":"succeeded"}\n\n')
  const stream = new ReadableStream({ start(controller) {
    controller.enqueue(bytes.slice(0, 39)); controller.enqueue(bytes.slice(39, 43)); controller.enqueue(bytes.slice(43)); controller.close()
  } })
  const events = []
  for await (const event of parseEventStream(stream)) events.push(event)
  assert.deepEqual(events.map(event => event.event), ['message_delta', 'run_completed'])
  assert.equal(events[0].data.content, '你好')
})
