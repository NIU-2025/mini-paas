import { computed, onMounted, onUnmounted, ref, watch } from 'vue'

// The selection is cached independently of the refresh counter. Never carry data
// across scopes, including when an old request finishes after a node switch.
export function useSelection(source, request, { retain = false, interval = 0 } = {}) {
  const result = ref(null), loading = ref(false), failed = ref(false), revision = ref(0)
  const selection = computed(source)
  watch([selection, revision], async ([current], [previous], cleanup) => {
    const controller = new AbortController()
    cleanup(() => controller.abort())
    if (!retain || current !== previous) result.value = null
    failed.value = false
    loading.value = Boolean(current)
    if (!current) return
    try {
      const response = await request(current, controller.signal)
      if (controller.signal.aborted) return
      if (retain && result.value && response.data.status === 'unavailable') failed.value = true
      else result.value = response.data
    } catch {
      if (!controller.signal.aborted) failed.value = true
    } finally {
      if (!controller.signal.aborted) loading.value = false
    }
  }, { immediate: true })
  function refresh() {
    if (!loading.value) revision.value++
  }
  if (interval) {
    let timer
    onMounted(() => { timer = setInterval(refresh, interval) })
    onUnmounted(() => clearInterval(timer))
  }
  return { result, loading, failed, refresh }
}

export function useMonitoring(fetcher, interval = 30000) {
  const { result: data, loading, failed: error, refresh } = useSelection(
    () => true, (_, signal) => fetcher({ signal }), { retain: true, interval }
  )
  const lastSuccess = computed(() => data.value?.collected_at)
  return { data, loading, error, lastSuccess, refresh }
}
