import { onMounted, onUnmounted, ref } from 'vue'

export function useMobileViewport() {
  const media = window.matchMedia('(max-width: 767px)')
  const mobile = ref(media.matches)
  const update = event => { mobile.value = event.matches }
  onMounted(() => media.addEventListener('change', update))
  onUnmounted(() => media.removeEventListener('change', update))
  return mobile
}
