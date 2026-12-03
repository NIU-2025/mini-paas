import { defineStore } from 'pinia'
import { getCurrentUser } from '../api/users'

export const useUserStore = defineStore('user', {
  state: () => ({ accessToken: sessionStorage.getItem('mini-paas-token'), user: null }),
  getters: {
    roles: state => state.user?.roles || [],
    isAuthenticated: state => !!state.accessToken && !!state.user,
    namespaceName: state => state.user?.namespace_name,
    namespaceStatus: state => state.user?.namespace_status,
  },
  actions: {
    setAuth(token, user) { this.accessToken = token; this.user = user; sessionStorage.setItem('mini-paas-token', token) },
    async fetchCurrentUser() { const { data } = await getCurrentUser(); this.user = data; return data },
    logout() { this.accessToken = null; this.user = null; sessionStorage.removeItem('mini-paas-token') },
    hasRole(role) { return this.roles.includes(role) },
  },
})
