import { defineStore } from 'pinia'
import { ref } from 'vue'

export const useSession = defineStore('session', () => {
  const token = ref('')
  function setToken(value: string) { token.value = value.trim() }
  return { token, setToken }
})
