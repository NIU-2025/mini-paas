// Keep the original row numbers for messages after empty rows have been omitted.
export function collectBuildSteps(rows) {
  const steps = [], rowNumbers = []
  for (const [index, row] of rows.entries()) {
    const name = row.name.trim()
    const hasCommand = Boolean(row.run.trim())
    if (!name && !hasCommand) continue
    const number = index + 1
    if (!name || !hasCommand) {
      return { error: { number, field: name ? 'run' : 'name', message: `请填写第 ${number} 个自定义步骤的${name ? '执行命令' : '用途'}，或删除该步骤。` } }
    }
    if (!Number.isInteger(row.timeout_seconds) || row.timeout_seconds < 1 || row.timeout_seconds > 900) {
      return { error: { number, field: 'timeout_seconds', message: `第 ${number} 个自定义步骤的超时时间应为 1 到 900 秒的整数。` } }
    }
    // Preserve whitespace in shell commands, including here-documents.
    steps.push({ ...row, name })
    rowNumbers.push(number)
  }
  return { steps, rowNumbers }
}

function validationIssue(issue, rowNumbers, runtimes) {
  const [, field, index, part] = issue?.loc || []
  const position = Number.isInteger(index) ? `第 ${index + 1} 项` : ''
  if (field === 'custom_steps') {
    if (!position) return { message: '自定义步骤过多，请删除不需要的步骤。', advanced: true }
    const number = rowNumbers[index] ?? index + 1
    const hints = {
      name: '请填写步骤用途，最多 100 个字符。',
      run: issue.type === 'value_error' ? '请移除命令中的敏感信息、特殊控制字符或受限操作。' : '请填写执行命令，最多 4096 个字符。',
      timeout_seconds: '超时时间应为 1 到 900 秒的整数。',
      shell: '请选择 bash 或 sh。'
    }
    return { number, field: part, message: `第 ${number} 个自定义步骤有误。${hints[part] || '请检查步骤设置。'}` }
  }
  const dependency = { system_packages: '系统', python_packages: 'pip', npm_packages: 'npm' }[field]
  if (issue?.type === 'too_long' && dependency) return { message: `${dependency} 依赖过多，请减少依赖数量。` }
  const hints = {
    base_image: '请重新选择基础镜像和版本。',
    system_packages: `请检查系统依赖${position}，可填写包名或包名加等号和版本号。`,
    python_packages: `请检查 pip 依赖${position}，例如 fastapi 或 fastapi==0.115.12。`,
    npm_packages: `请检查 npm 依赖${position}，例如 vite 或 vite@6.3.5。`,
    runtimes: runtimes[index]?.name === 'node' ? '请检查 Node.js 版本，例如 22，或留空使用默认版本。' : '请检查 Python 版本，例如 3.11，或留空使用默认版本。',
    metadata: index === 'description' ? '请检查镜像说明，最多 500 个字符。' : '请检查展示名称，最多 100 个字符。'
  }
  if (hints[field]) return { message: hints[field], advanced: index === 'description' }
  if (issue?.msg?.includes('重复')) return { message: '请删除重复的依赖或运行环境后再提交。' }
  if (issue?.msg?.includes('敏感信息')) {
    return { message: '请检查展示名称、镜像说明和步骤用途，移除敏感信息或特殊控制字符。', advanced: true }
  }
  return { message: '请检查所选镜像版本、依赖名称和自定义步骤后再提交。' }
}

export function buildRequestIssue(error, rowNumbers = [], runtimes = []) {
  const status = error.response?.status
  const detail = error.response?.data?.detail
  if (status === 401) return { message: '登录已过期，请重新登录。' }
  if (status === 403) return { message: '当前账号没有镜像构建权限，请联系管理员。' }
  if (!status || status >= 500) {
    return { message: '暂时无法确认提交结果。请稍后刷新构建任务列表，确认没有相同任务后再提交。' }
  }
  if (Array.isArray(detail)) return validationIssue(detail[0], rowNumbers, runtimes)
  if (typeof detail === 'string' && /[\u4e00-\u9fff]/.test(detail)) {
    if (detail.includes('自定义步骤总时长')) return { message: '自定义步骤的总时长超过限制，请缩短超时时间。', advanced: true }
    if (detail.includes('Registry')) return { message: '无法核对镜像仓库中的镜像，请联系运维人员检查仓库连接和权限。' }
    if (detail.includes('uv 解析器')) return { message: '无法使用指定的 Python 版本，请检查版本号或留空使用默认版本。' }
    if (detail.includes('软件包索引')) return { message: '找不到所需的系统依赖，请检查包名和版本，或联系运维人员更新软件包列表。' }
    if (detail.includes('无法解析')) return { message: '无法获取基础镜像或构建工具，请检查所选版本，或联系运维人员检查下载服务。' }
    if (detail.includes('Digest')) return { message: '已登记的镜像与仓库中的内容不一致，请联系运维人员核对。' }
    return { message: detail }
  }
  return { message: '未能完成操作，请刷新任务列表并检查构建设置。' }
}

export function buildFailureMessage(task, log) {
  if (task.status === 'failed' && /error mounting "proc"[^\n]*operation not permitted/i.test(log)) {
    return '构建节点无法启动安装环境。请联系运维人员检查构建节点的容器挂载权限，修复后再重试。'
  }
  if (task.error_message?.includes('Kubernetes 拒绝')) return '集群未接受构建任务，请联系运维人员检查构建权限和可用资源。'
  if (task.error_message?.includes('Registry')) return '无法核对镜像仓库中的内容，请联系运维人员检查仓库连接和权限。'
  if (task.error_message?.includes('Job 已被删除')) return '集群中的构建或扫描任务已被删除，请确认原因后重试。'
  if (task.error_message && !/[\u4e00-\u9fff]/.test(task.error_message)) return '任务未完成，请在镜像管理中查看构建日志或联系运维人员。'
  return task.error_message
}
