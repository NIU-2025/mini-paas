import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
import { createRouter, createWebHistory } from 'vue-router'
import App from './App.vue'
import Home from './views/HomeView.vue'

createApp(App).use(createPinia()).use(ElementPlus).use(createRouter({ history: createWebHistory(), routes: [{ path: '/', component: Home }] })).mount('#app')
