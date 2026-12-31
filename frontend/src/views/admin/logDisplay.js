const labels={
  succeeded:'成功',failed:'失败',running:'执行中',completed:'已完成',pending:'待处理',processing:'处理中',resolved:'已解决',ignored:'已忽略',
  never:'尚未检测',absent:'未部署',unconfirmed:'状态不可确认',deployed:'已部署',suspended:'已暂停',stale:'检测未更新',disabled:'已停用',
  unconfigured:'未配置',checked:'已检测',healthy:'正常',unavailable:'检测失败',timeout:'超时未完成',interrupted:'检测中断',partial:'部分失败',
  no_samples:'暂无样本',no_new_data:'暂无新样本',insufficient_data:'样本不足',waiting:'待触发',firing:'告警中',recovering:'等待恢复确认',
  recovered:'已恢复',unknown:'无法确认',mixed:'对象状态不一',abnormal:'异常',skipped:'跳过',Complete:'任务完成',Failed:'任务失败',
  INFO:'信息',WARNING:'警告',ERROR:'错误',CRITICAL:'严重',DEBUG:'调试',submitted:'已提交',accepted:'已接受',not_started:'未开始',
  starting:'启动中',stopping:'停止中',idle:'空闲',ready:'已就绪',stopped:'已停止',deleted:'已删除',approved:'已批准',rejected:'已拒绝',
  awaiting_approval:'等待审批',not_required:'无需审批',denied:'已拒绝',degraded:'已降级',expired:'已过期',cancelled:'已取消'
}
export const state=v=>typeof v==='boolean'?(v?'是':'否'):labels[v]??v??'—'
export const tone=v=>['firing','CRITICAL','ERROR','failed','unavailable','timeout'].includes(v)?'danger':['healthy','recovered','completed','succeeded','resolved'].includes(v)?'success':['waiting','stale','WARNING','mixed','recovering','processing'].includes(v)?'warning':'info'
export function time(v){
  if(!v)return '—'
  const date=new Date(/Z$|[+-]\d\d:\d\d$/.test(v)?v:v+'Z')
  return Number.isNaN(date.valueOf())?'—':date.toLocaleString('zh-CN',{hour12:false})
}
export const elapsed=v=>v==null?'—':v<1000?v+' ms':(v/1000).toFixed(3)+' 秒'
export function span(seconds){
  if(seconds==null)return '—'
  return seconds<60?seconds+' 秒':seconds<3600?Math.floor(seconds/60)+' 分钟':(seconds/3600).toFixed(1)+' 小时'
}
export function metric(m){
  if(!m)return '无检测证据'
  if(m.total!=null)return m.total?m.failed+'/'+m.total+' 次失败 · '+(100*m.failed/m.total).toFixed(1)+'%':'暂无样本'
  if(m.value==null)return '无有效读数'
  if(m.unit==='%')return Number(m.value).toFixed(1)+'%'
  return m.value===0?'本次正常':'连续异常 '+m.streak+' 次'
}
export const ids=['run_id','operation_id','correlation_id','http_request_id','trace_id','tool_call_id','resource_id','incident_id','job_uid','pod_uid','step_id','conversation_id','provider_request_id','observation_id']
export const types={instance:'实例操作',authentication:'认证与权限',agent:'助手与模型',rag:'知识检索与索引',controller:'控制器变更',task:'镜像与任务',dependency:'依赖与工作负载',general:'业务信息'}
