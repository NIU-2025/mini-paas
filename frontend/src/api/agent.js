import api from './client.js'
import { parseEventStream } from '../utils/agent-stream.js'

export const listConversations = () => api.get('/agent/conversations').then(r => r.data)
export const createConversation = title => api.post('/agent/conversations', { title }).then(r => r.data)
export const updateConversation = (id, changes) => api.patch(`/agent/conversations/${id}`, changes).then(r => r.data)
export const deleteConversation = id => api.delete(`/agent/conversations/${id}`)
export const listMessages = (id, beforeSequence, signal) => api.get(`/agent/conversations/${id}/messages`, {
  signal, params: beforeSequence ? { before_sequence: beforeSequence } : {},
}).then(r => r.data)
export const listMemories = () => api.get('/agent/memories').then(r => r.data)
export const updateMemory = (id, memory_value) => api.patch(`/agent/memories/${id}`, { memory_value }).then(r => r.data)
export const deleteMemory = id => api.delete(`/agent/memories/${id}`)
export const cancelRun = id => api.post(`/agent/runs/${id}/cancel`).then(r => r.data)
export const getRun = (id, signal) => api.get(`/agent/runs/${id}`, { signal }).then(r => r.data)
export const getOperation = id => api.get(`/agent/operations/${encodeURIComponent(id)}`).then(r => r.data)
export const decideOperation = (id, decision) => api.post(`/agent/operations/${id}/decision`, { decision }).then(r => r.data)
export const operationAudits = params => api.get('/agent/operation-audits', { params }).then(r => r.data)
export const adminOperationAudits = params => api.get('/admin/agent/operation-audits', { params }).then(r => r.data)
export const adminOperationAudit = id => api.get(`/admin/agent/operation-audits/${encodeURIComponent(id)}`).then(r => r.data)
export const agentMetrics = () => api.get('/admin/agent/metrics').then(r => r.data)
export const agentRuns = params => api.get('/admin/agent/runs', { params }).then(r => r.data)
export const agentTrace = (id, cursor) => api.get(`/admin/agent/runs/${id}/trace`, { params: cursor ? { cursor } : {} }).then(r => r.data)
export const personalRuns = params => api.get('/agent/runs', { params }).then(r => r.data)
export const personalTrace = (id, cursor) => api.get(`/agent/runs/${id}/trace`, { params: cursor ? { cursor } : {} }).then(r => r.data)
export const monitoringApi = admin => admin
  ? { runs: agentRuns, trace: agentTrace }
  : { runs: personalRuns, trace: personalTrace }
export const agentTools = () => api.get('/admin/agent/tools').then(r => r.data)
export const agentExecutions = params => api.get('/admin/agent/tool-executions', { params }).then(r => r.data)
export const agentToolStatistics = params => api.get('/admin/agent/tool-statistics', { params }).then(r => r.data)

export async function chat(id, payload, onEvent, signal) {
  const token = sessionStorage.getItem('mini-paas-token')
  const response = await fetch(`/api/agent/conversations/${encodeURIComponent(id)}/chat`, {
    method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    signal,
    body: JSON.stringify(payload),
  })
  if (response.status === 401) {
    sessionStorage.removeItem('mini-paas-token')
    window.dispatchEvent(new Event('mini-paas-auth-expired'))
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw new Error(typeof body.detail === 'string' ? body.detail : '发送失败，请稍后重试')
  }
  if (!response.headers.get('content-type')?.includes('text/event-stream')) {
    const data = await response.json()
    onEvent({ event: 'existing_run', data })
    return
  }
  for await (const event of parseEventStream(response.body)) onEvent(event)
}
