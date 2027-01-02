export const identity = role => ({user:'普通用户',admin:'管理员'}[role] || '未采集')
export const duration = ms => ms == null ? '—' : (ms/1000).toFixed(2)+' 秒'
export const percent = (n,d) => d ? (100*n/d).toFixed(1)+'% ('+n+'/'+d+')' : '—'
export function time(value) {
  if(!value) return '—'
  const date=new Date(/Z$|[+-]\d\d:\d\d$/.test(value)?value:value+'Z')
  return date.toLocaleString('sv-SE',{timeZone:'Asia/Shanghai',hour12:false})
}
export function tokens(u) {
  if(!u?.calls) return '—'
  if(u.tokens==null) return '未返回'
  return (u.tokens/1000).toFixed(3)+'K'+(u.known<u.calls?' (仅 '+u.known+'/'+u.calls+' 次)':'')
}
