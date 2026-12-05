import { defineStore } from 'pinia'

export const useLayoutStore = defineStore('layout', {
  state: () => ({
    collapsed: localStorage.getItem('mini-paas-sidebar') === null
      ? window.matchMedia('(min-width: 768px) and (max-width: 1199px)').matches
      : localStorage.getItem('mini-paas-sidebar') === 'collapsed',
  }),
  actions: {
    toggle() {
      this.collapsed = !this.collapsed
      localStorage.setItem('mini-paas-sidebar', this.collapsed ? 'collapsed' : 'expanded')
    },
  },
})
