import { onMounted, onUnmounted, ref } from 'vue'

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
