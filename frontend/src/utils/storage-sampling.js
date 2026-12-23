// Limit automatic work to the visible page and share in-flight requests within it.
export function createStorageSamplingQueue({ sample, onStart, onSuccess, onFailure, concurrency = 2 }) {
  const jobs = new Map()
  let pending = [], active = 0, disposed = false
  function pump() {
    while (!disposed && active < concurrency && pending.length) {
      const job = pending.shift()
      job.active = true; active++
      onStart(job.key, job.target)
      Promise.resolve().then(() => sample(job.target, job.controller.signal))
        .then(value => { if (!disposed) onSuccess(job.key, value, job.target) })
        .catch(error => { if (!disposed && !job.controller.signal.aborted) onFailure(job.key, error, job.target) })
        .finally(() => { jobs.delete(job.key); active--; pump() })
    }
  }
  return {
    enqueue(key, target) {
      if (disposed || jobs.has(key)) return false
      const job = { key, target, active:false, controller:new AbortController() }
      jobs.set(key, job); pending.push(job); pump(); return true
    },
    retain(keys) {
      pending = pending.filter(job => {
        if (keys.has(job.key)) return true
        jobs.delete(job.key); return false
      })
    },
    dispose() {
      disposed = true; pending = []
      for (const job of jobs.values()) job.controller.abort()
      jobs.clear()
    },
  }
}

export function storageSampleTarget(kind, row) {
  if (kind === 'pvc' && row.bound_verified && row.namespace && row.name && row.uid)
    return { namespace:row.namespace, name:row.name, uid:row.uid }
  if (kind === 'pv' && row.claim_namespace && row.claim_name && row.claim_uid)
    return { namespace:row.claim_namespace, name:row.claim_name, uid:row.claim_uid }
  return null
}
export const storageSampleKey = target => JSON.stringify([target.namespace,target.name,target.uid])
