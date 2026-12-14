import test from 'node:test'
import assert from 'node:assert/strict'
import { buildFailureMessage, buildRequestIssue, collectBuildSteps } from '../src/utils/imageBuilds.js'

const step = { name: '', run: '', shell: 'bash', timeout_seconds: 300 }
const invalid = (loc, type) => ({
  response: { status: 422, data: { detail: [{ loc: ['body', ...loc], type, msg: 'String should have at least 1 character' }] } }
})

test('blank rows are ignored and shell content is preserved', () => {
  const command = "cat <<'END'\n  value\nEND\n"
  const result = collectBuildSteps([{ ...step, run: ' \n' }, { ...step, name: ' 写入配置 ', run: command }])
  assert.deepEqual(result.steps, [{ ...step, name: '写入配置', run: command }])
  assert.deepEqual(result.rowNumbers, [2])
  assert.deepEqual(collectBuildSteps([step]).steps, [])
})

test('partially completed steps point at the correct original field', () => {
  for (const [row, field] of [
    [{ name: '安装' }, 'run'], [{ run: 'echo ok' }, 'name'],
    [{ name: '输出', run: 'echo ok', timeout_seconds: null }, 'timeout_seconds']
  ]) {
    const { error, steps } = collectBuildSteps([step, { ...step, ...row }])
    assert.equal(steps, undefined)
    assert.equal(error.field, field)
    assert.match(error.message, /第 2 个自定义步骤/)
  }
})

test('server validation points back to the original row without technical text', () => {
  const issue = buildRequestIssue(invalid(['custom_steps', 0, 'run'], 'value_error'), [3])
  assert.equal(issue.number, 3)
  assert.match(issue.message, /第 3 个自定义步骤.*受限操作/)
  assert.doesNotMatch(issue.message, /custom_steps|String|value_error/)
  assert.match(buildRequestIssue(invalid(['python_packages', 0, 'name'])).message, /pip 依赖第 1 项/)
  assert.match(buildRequestIssue(invalid(['runtimes', 0, 'version']), [], [{ name: 'node' }]).message, /Node.js/)
})

test('connection errors keep submission outcome uncertain and hide server output', () => {
  for (const error of [{}, { response: { status: 502, data: '<html>Bad Gateway</html>' } }]) {
    assert.match(buildRequestIssue(error).message, /刷新构建任务列表/)
  }
})

test('mount permission failures are explained separately from other build errors', () => {
  const task = { status: 'failed', error_message: '镜像构建或推送失败，请查看构建日志' }
  assert.match(buildFailureMessage(task, 'error mounting "proc" to rootfs at "/proc": operation not permitted'), /构建节点.*挂载权限/)
  assert.equal(buildFailureMessage(task, 'failed to install a package'), task.error_message)
})
