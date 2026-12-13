import { onMounted, onUnmounted, ref, watch } from 'vue'

// Only a changed selection or explicit refresh reloads history and diagnostics.
export function useSelection(source, request) {
  const result = ref(null), loading = ref(false), failed = ref(false), revision = ref(0)
  watch([source, revision], async ([selection], _, cleanup) => {
    const controller = new AbortController()
    cleanup(() => controller.abort())
    result.value = null
    failed.value = false
    loading.value = Boolean(selection)
    if (!selection) return
    try {
      const response = await request(selection, controller.signal)
      if (!controller.signal.aborted) result.value = response.data
    } catch {
      if (!controller.signal.aborted) failed.value = true
    } finally {
      if (!controller.signal.aborted) loading.value = false
    }
  }, { immediate: true })
  return { result, loading, failed, refresh: () => revision.value++ }
}

export function useMonitoring(fetcher) {
  const data = ref(null), loading = ref(false), error = ref(false), lastSuccess = ref(null)
  let timer, controller, disposed = false
  async function refresh() {
    if (loading.value || disposed) return
    loading.value = true
    controller = new AbortController()
    try {
      const response = await fetcher({ signal: controller.signal })
      if (!disposed) { data.value = response.data; error.value = false; lastSuccess.value = response.data.collected_at || new Date().toISOString() }
    } catch { if (!disposed) error.value = true }
    finally { if (!disposed) loading.value = false }
  }
  onMounted(() => { refresh(); timer = setInterval(refresh, 30000) })
  onUnmounted(() => { disposed = true; clearInterval(timer); controller?.abort() })
  return { data, loading, error, lastSuccess, refresh }
}
