import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { parse } from '@vue/compiler-sfc'
import { createSSRApp, h } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { canOpenTerminal } from '../src/utils/terminal.js'

const template = parse(readFileSync(new URL('../src/components/InstanceActions.vue', import.meta.url), 'utf8')).descriptor.template.content
const running = { creation_status:'created', desired_state:'running', operation_status:'idle', pod_ready:true, pod_name:'pod' }

async function render(row, busy = false) {
  const app = createSSRApp({ template, setup: () => ({ row, busy, canOpenTerminal, emit: () => {}, command: () => {} }) })
  app.component('el-button', { setup: (_, { attrs, slots }) => () => h('button', attrs, slots.default?.()) })
  app.component('el-dropdown', { setup: (_, { slots }) => () => h('div', [slots.default?.(), slots.dropdown?.()]) })
  app.component('el-dropdown-menu', { setup: (_, { slots }) => () => h('div', slots.default?.()) })
  app.component('el-dropdown-item', { setup: (_, { slots }) => () => h('span', slots.default?.()) })
  return renderToString(app)
}

test('common actions are visible and SSH follows the instance setting', async () => {
  const html = await render({ ...running, ssh_enabled:true })
  const buttons = [...html.matchAll(/<button[^>]*>(.*?)<\/button>/gs)].map(match => match[1].replace(/<[^>]+>/g, '').trim())
  assert.deepEqual(buttons, ['终端', 'SSH连接', '停止', '重启', '删除', '更多 ⌄'])
  assert.match(html, /查看详情/)
  assert.match(html, /查看日志/)
  const withoutSSH = await render({ ...running, ssh_enabled:false })
  assert.doesNotMatch(withoutSSH, /SSH连接|SSH 连接/)
})

test('stopped and busy instances keep safe disabled controls and start remains available', async () => {
  const stopped = await render({ ...running, desired_state:'stopped', pod_ready:false, ssh_enabled:true })
  assert.match(stopped, /<button[^>]*disabled[^>]*>终端<\/button>/)
  assert.match(stopped, /<button[^>]*disabled[^>]*>SSH连接<\/button>/)
  assert.match(stopped, /<button(?![^>]*disabled)[^>]*>启动<\/button>/)
  assert.match(stopped, /<button[^>]*disabled[^>]*>停止<\/button>/)
  assert.match(stopped, /<button[^>]*disabled[^>]*>重启<\/button>/)
  const busy = await render({ ...running, ssh_enabled:true }, true)
  for (const label of ['终端', 'SSH连接', '停止', '重启', '删除']) assert.match(busy, new RegExp(`<button[^>]*disabled[^>]*>${label}</button>`))
})
