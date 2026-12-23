import { computed, reactive, ref, watch } from 'vue'
import { defineStore } from 'pinia'
import { ApiError, createApi } from './api'
import { useSession } from './session'
import type { ChatResult } from './types'

interface ChatTurn {
  question: string
  result?: ChatResult
  error?: string
}

interface Conversation {
  id: string
  title: string
  updatedAt: number
  turns: ChatTurn[]
  draft: string
}

interface SavedHistory {
  activeId: string | null
  conversations: Conversation[]
}

const storageKey = 'zhivai.chat-history.v1'

function uniqueId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), value => value.toString(16).padStart(2, '0')).join('')
}

function restoreHistory(key: string): SavedHistory {
  try {
    const raw = localStorage.getItem(key)
    if (raw) {
      const saved = JSON.parse(raw) as SavedHistory
      if (Array.isArray(saved.conversations)) {
        return {
          activeId: saved.activeId,
          conversations: saved.conversations.filter(item => item && typeof item.id === 'string' && Array.isArray(item.turns)).map(item => ({
            ...item,
            draft: typeof item.draft === 'string' ? item.draft : '',
            turns: item.turns.map(turn => turn.result || turn.error ? turn : { ...turn, error: '页面重新打开，之前的回答未能保存。请重新发送。' }),
          })),
        }
      }
    }
  } catch { /* 浏览器存储不可用时仍可继续问答。 */ }
  return { activeId: null, conversations: [] }
}

export const useChatHistory = defineStore('chatHistory', () => {
  const session = useSession()
  const scopes = reactive(new Map<string, SavedHistory>())
  const temporaryScopes = new Map<string, string>()
  const currentScope = ref<string | null>(storageKey)
  scopes.set(storageKey, restoreHistory(storageKey))
  const storageAvailable = ref(true)
  const current = computed(() => currentScope.value ? scopes.get(currentScope.value) : undefined)
  const activeId = computed(() => current.value?.activeId ?? null)
  const active = computed(() => current.value?.conversations.find(item => item.id === activeId.value))
  const history = computed(() => [...(current.value?.conversations ?? [])].sort((a, b) => b.updatedAt - a.updatedAt))
  const isPending = (item: Conversation) => item.turns.some(turn => !turn.result && !turn.error)
  const busy = computed(() => active.value ? isPending(active.value) : false)
  const draft = computed({
    get: () => active.value?.draft ?? '',
    set: (value: string) => { if (active.value) active.value.draft = value },
  })

  function persist(scope: string, state: SavedHistory) {
    if (scope.startsWith('memory:')) {
      storageAvailable.value = false
      return
    }
    try {
      localStorage.setItem(scope, JSON.stringify(state))
      storageAvailable.value = true
    } catch { storageAvailable.value = false }
  }

  function select(id: string) {
    if (currentScope.value && current.value?.conversations.some(item => item.id === id)) {
      current.value.activeId = id
      persist(currentScope.value, current.value)
    }
  }

  function newConversation() {
    if (!current.value) return
    if (active.value && !active.value.turns.length && !active.value.draft.trim()) return
    const id = uniqueId()
    current.value.conversations.push({ id, title: '新问答', updatedAt: Date.now(), turns: [], draft: '' })
    select(id)
  }

  function ensureActive() {
    if (!active.value) {
      if (history.value.length) select(history.value[0].id)
      else newConversation()
    }
  }

  // 访问令牌改变时切换历史的存储范围，避免不同权限会话混用记录。
  watch(() => session.token, async (token) => {
    currentScope.value = null
    let scope = storageKey
    if (token) {
      if (crypto.subtle) {
        const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(token))
        scope += '.' + Array.from(new Uint8Array(digest), value => value.toString(16).padStart(2, '0')).join('')
      } else {
        // 非安全上下文无法计算令牌摘要，此时仅在本次页面内保存。
        scope = temporaryScopes.get(token) ?? `memory:${uniqueId()}`
        temporaryScopes.set(token, scope)
      }
    }
    if (session.token !== token) return
    if (!scopes.has(scope)) scopes.set(scope, restoreHistory(scope))
    currentScope.value = scope
    storageAvailable.value = !scope.startsWith('memory:')
    ensureActive()
  }, { immediate: true })

  async function send() {
    const conversation = active.value
    const scope = currentScope.value
    const state = current.value
    const message = conversation?.draft.trim()
    if (!scope || !state || !conversation || !message || isPending(conversation)) return
    const index = conversation.turns.length
    conversation.turns.push({ question: message })
    conversation.draft = ''
    if (index === 0) conversation.title = message.slice(0, 28)
    conversation.updatedAt = Date.now()
    persist(scope, state)

    // 绑定当前请求的访问令牌，离开页面或切换会话也不会取消这次请求。
    const token = session.token
    const api = createApi(() => token)
    try {
      conversation.turns[index].result = await api.chat(message)
    } catch (error) {
      conversation.turns[index].error = error instanceof ApiError
        ? `${error.message}（请检查模型配置后重试）` : '问答请求失败，请稍后重试。'
    } finally {
      conversation.updatedAt = Date.now()
      persist(scope, state)
    }
  }

  return { active, activeId, history, busy, draft, storageAvailable, isPending, select, newConversation, send }
})
