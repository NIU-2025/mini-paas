// Text comparison is a display aid only; authoritative changes come from the server.
export function lineDiff(before, after) {
  const a = before.split('\n'), b = after.split('\n')
  const pairs = []
  if (a.length * b.length <= 1000000) {
    const dp = Array.from({ length: a.length + 1 }, () => new Uint32Array(b.length + 1))
    for (let i = a.length - 1; i >= 0; i--) for (let j = b.length - 1; j >= 0; j--)
      dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1])
    let i = 0, j = 0
    while (i < a.length || j < b.length) {
      if (i < a.length && j < b.length && a[i] === b[j]) { pairs.push({ left: a[i], right: b[j], leftNo: ++i, rightNo: ++j, type: 'same' }); continue }
      const left = [], right = []
      while ((i < a.length || j < b.length) && !(i < a.length && j < b.length && a[i] === b[j])) {
        if (j >= b.length || (i < a.length && dp[i + 1][j] >= dp[i][j + 1])) left.push({ value: a[i], no: ++i })
        else right.push({ value: b[j], no: ++j })
      }
      for (let n = 0; n < Math.max(left.length, right.length); n++) pairs.push({ left: left[n]?.value, right: right[n]?.value, leftNo: left[n]?.no, rightNo: right[n]?.no, type: 'change' })
    }
  } else {
    // Bounded memory for large files: show every line, conservatively marked changed.
    for (let i = 0; i < Math.max(a.length, b.length); i++) pairs.push({ left: a[i], right: b[i], leftNo: i < a.length ? i + 1 : null, rightNo: i < b.length ? i + 1 : null, type: a[i] === b[i] ? 'same' : 'change' })
  }
  return pairs
}

export function displayValue(present, value) {
  if (!present) return '（不存在）'
  if (typeof value === 'string') return value
  return JSON.stringify(value, null, 2)
}

export function valueType(present, value) {
  if (!present) return '不存在'
  if (value === null) return 'null'
  if (Array.isArray(value)) return '数组'
  return ({ string: '字符串', number: '数字', boolean: '布尔值', object: '对象' })[typeof value] || '未知类型'
}

export function inlineParts(before, after) {
  let first = 0, last = 0
  while (first < before.length && first < after.length && before[first] === after[first]) first++
  while (last < before.length - first && last < after.length - first && before[before.length - 1 - last] === after[after.length - 1 - last]) last++
  const parts = value => [value.slice(0, first), value.slice(first, value.length - last), last ? value.slice(-last) : '']
  return [parts(before), parts(after)]
}
