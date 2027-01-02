const fields = {
  title:'名称', question:'用户问题', allow:'候选工具', cases:'样本列表', id:'样本编号',
  role:'测试身份', history:'多轮历史', args:'工具参数', fixtures:'模拟返回', order:'步骤依赖',
  scope:'评测层级', approval:'模拟审批', final:'预期终态', facts:'回答应包含',
  banned:'回答禁止包含', must:'必须调用', forbid:'禁止调用', alternatives:'替代工具',
  runs:'重复次数', tokens:'实验预算', calls:'调用上限', timeout:'试次时长', concurrency:'并发数',
  model:'被测模型', version:'发布版本', category:'评测集类型', reason:'评分理由'
}

function describe(issue, field) {
  const type = issue.type
  if (field === 'question' && ['missing','string_too_short'].includes(type)) return '请填写用户问题'
  if (field === 'allow' && ['missing','too_short'].includes(type)) return '请至少选择一个候选工具'
  const label = fields[field] || '输入内容'
  if (type === 'missing') return '请补充' + label
  if (type === 'extra_forbidden') return '请移除不支持的字段'
  if (type === 'string_too_long') return label + '过长'
  if (type === 'too_long') return label + '数量过多'
  if (type === 'value_error') {
    const msg = String(issue.msg).replace(/^Value error, /, '')
    if (/[一-龥]/.test(msg)) return msg.slice(0,240)
    return '请检查工具参数、依赖关系和评分断言'
  }
  return label + '格式或取值不正确'
}

export function evaluationError(error) {
  const detail = error.response?.data?.detail
  if (!Array.isArray(detail) || !detail.length) {
    if (typeof detail === 'string' && /[一-龥]/.test(detail) && detail.length<=240) return {text:detail}
    return {text:error.response ? '请求失败，请稍后重试' : '无法连接服务，请检查网络后重试'}
  }
  const groups = new Map()
  for (const issue of detail) {
    const loc = Array.isArray(issue?.loc) ? issue.loc : []
    const pos = loc.indexOf('cases')
    const index = pos >= 0 && Number.isInteger(loc[pos+1]) ? loc[pos+1] : null
    const field = index === null ? loc.at(-1) : loc[pos+2]
    if (!groups.has(index)) groups.set(index, new Set())
    groups.get(index).add(describe(issue || {}, field))
  }
  const issues = [...groups].map(([i,m])=>({index:i,text:(i===null?'':'第 '+(i+1)+' 条样本：')+[...m].join('，')}))
  const [index, messages] = groups.entries().next().value
  const prefix = index === null ? '' : '第 ' + (index+1) + ' 条样本：'
  const more = groups.size > 1 || messages.size > 3 ? '。另有其他错误，请修正后重试' : ''
  return {index, issues, text:prefix + [...messages].slice(0,3).join('，') + more}
}
