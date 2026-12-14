<script setup>
defineProps({ name: { type: String, required: true } })
const paths = {
  knowledge: 'M5 3h11l4 4v14H5z M15 3v5h5 M9 12h7 M9 16h5',
  refresh: 'M20 11a8 8 0 1 0-2 6 M20 4v7h-7',
  warning: 'M12 3 2 20h20L12 3Z M12 9v4m0 3h.01',
  target: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M12 12h.01',
  overview: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  instances: 'M4 6h16v12H4z M8 10h.01 M11 10h5 M8 14h.01 M11 14h5',
  monitoring: 'M3 18h18 M5 15l4-4 3 2 6-7 2 2',
  cluster: 'M5 5h14v5H5z M5 14h14v5H5z M8 7.5h.01 M8 16.5h.01 M12 7.5h4 M12 16.5h4',
  users: 'M16 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2 M10.5 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z M18 8a3 3 0 0 1 0 6 M19 16a4 4 0 0 1 2 3.5V21',
  images: 'm12 3 8 4.5v9L12 21l-8-4.5v-9L12 3z M4 7.5l8 4.5 8-4.5 M12 12v9',
  agent: 'M4 5h16v12H9l-5 4V5z M8 10h8 M8 13h5',
}
</script>
<template><svg class="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path :d="paths[name]" /></svg></template>
<style scoped>.nav-icon{width:19px;height:19px;flex:none}</style>
