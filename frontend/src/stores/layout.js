import { defineStore } from 'pinia'

export const useLayoutStore = defineStore('layout', {
  state: () => ({
    preference: localStorage.getItem('mini-paas-sidebar'),
    collapsed: localStorage.getItem('mini-paas-sidebar') === null
      ? window.matchMedia('(min-width: 768px) and (max-width: 1199px)').matches
      : localStorage.getItem('mini-paas-sidebar') === 'collapsed',
  }),
  actions: {
    toggle() {
      this.collapsed = !this.collapsed
      this.preference = this.collapsed ? 'collapsed' : 'expanded'
      localStorage.setItem('mini-paas-sidebar', this.preference)
    },
    syncViewport() {
      if (this.preference === null && window.innerWidth >= 768) {
        this.collapsed = window.matchMedia('(max-width: 1199px)').matches
      }
    },
  },
})
