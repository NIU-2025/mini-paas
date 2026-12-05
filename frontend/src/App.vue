<script setup>
import AppLayout from './layouts/AppLayout.vue'
</script>
<template><router-view v-slot="{ Component, route }"><AppLayout v-if="route.meta.auth"><component :is="Component" /></AppLayout><component :is="Component" v-else /></router-view></template>
