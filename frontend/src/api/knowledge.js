import api from './client.js'
import { uploadPercent, saveFile } from '../utils/knowledge.js'

const docs = '/knowledge/documents'
const jobs = '/knowledge/jobs/'
export const documents = params => api.get(docs, { params })
export const detail = id => api.get(docs + '/' + id)
export const versions = id => api.get(docs + '/' + id + '/versions')
export const chunks = (id, version, page) => api.get(docs + '/' + id + '/versions/' + version + '/chunks', { params: { page, page_size: 5 } })
export const job = id => api.get(jobs + id)
export const retry = id => api.post(jobs + id + '/retry')
export const remove = id => api.delete(docs + '/' + id)
export function upload(id, file, fields, progress) {
  const data = new FormData()
  data.append('file', file)
  if (!id) Object.entries(fields).forEach(([key, value]) => data.append(key, value))
  return api.post(id ? docs + '/' + id + '/versions' : docs, data, {
    timeout: 180000, onUploadProgress: event => progress(uploadPercent(event))
  })
}
export async function download(id, version) {
  const result = await api.get(docs + '/' + id + '/download', {
    params: { version_id: version.id }, responseType: 'blob', timeout: 180000
  })
  saveFile(result.data, version.original_filename)
}
