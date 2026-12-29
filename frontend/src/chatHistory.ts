import { computed, markRaw, reactive, ref, watch } from 'vue'
import { defineStore } from 'pinia'
import { ApiError, createApi } from './api'
import { useSession } from './session'
import type { ChatConversationRecord, ChatResult, ChatTurnRecord, ImportedConversation } from './types'

interface Conversation {
  id: string
  title: string
  updatedAt: number
  turns: ChatTurnRecord[]
  draft: string
}

interface HistoryState {
  activeId: string | null
  conversations: Conversation[]
  loading: boolean
  creating: boolean
  deleting: boolean
  inFlight: number
  error: string
}

function uniqueId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), value => value.toString(16).padStart(2, '0')).join('')
}

function fromRecord(record: ChatConversationRecord, draft = ''): Conversation {
  return { id: record.id, title: record.title, updatedAt: Date.parse(record.updated_at), turns: record.turns, draft }
}

function errorText(error: unknown) {
  return error instanceof ApiError ? error.message : '无法连接服务，请稍后重试。'
}

async function importLegacy(token: string) {
  let key = 'zhivai.chat-history.v1'
  if (token) {
    if (!crypto.subtle) return
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(token))
    key += '.' + Array.from(new Uint8Array(digest), value => value.toString(16).padStart(2, '0')).join('')
  }
  let items: ImportedConversation[]
  try {
    if (localStorage.getItem(key + '.imported')) return
    const raw = localStorage.getItem(key)
    if (!raw) return
    const stored = JSON.parse(raw) as { conversations: { id: string; title: string; updatedAt: number; turns: { question: string; result?: ChatResult; error?: string }[] }[] }
    items = stored.conversations.map(item => ({
      id: item.id, title: item.title, updated_at: new Date(item.updatedAt).toISOString(),
      turns: item.turns.map(turn => ({ question: turn.question, result: turn.result, error: turn.error })),
    }))
  } catch { return }
  const api = createApi(() => token)
  for (let index = 0; index < items.length; index += 100) await api.importConversations(items.slice(index, index + 100))
  try { localStorage.setItem(key + '.imported', '1') } catch { /* 服务端按会话 ID 去重，可安全重试导入。 */ }
}

export const useChatHistory = defineStore('chatHistory', () => {
  const session = useSession()
  const scopes = reactive(new Map<string, HistoryState>())
  const streaming = reactive(new Map<string, { controller: AbortController; stage: string }>())
  const stopping = reactive(new Set<string>())
  const scope = ref(session.token)
  const current = computed(() => scopes.get(scope.value))
  const activeId = computed(() => current.value?.activeId ?? null)
  const active = computed(() => current.value?.conversations.find(item => item.id === activeId.value))
  const history = computed(() => [...(current.value?.conversations ?? [])].sort((a, b) => b.updatedAt - a.updatedAt))
  const isPending = (item: Conversation) => item.turns.some(turn => turn.status === 'pending')
  const busy = computed(() => active.value ? isPending(active.value) : false)
  const pendingTurn = computed(() => active.value?.turns.find(turn => turn.status === 'pending'))
  const activeStream = computed(() => pendingTurn.value ? streaming.get(pendingTurn.value.id) : undefined)
  const canStop = computed(() => Boolean(activeStream.value && activeStream.value.stage !== '正在停止…'))
  const progress = computed(() => pendingTurn.value && stopping.has(pendingTurn.value.id) ? '正在停止…' : activeStream.value?.stage || '正在查询并生成回答…')
  const loading = computed(() => current.value?.loading || current.value?.creating || current.value?.deleting || false)
  const historyError = computed(() => current.value?.error ?? '')
  const draft = computed({
    get: () => active.value?.draft ?? '',
    set: (value: string) => { if (active.value) active.value.draft = value },
  })

  function select(id: string) {
    if (current.value?.conversations.some(item => item.id === id)) current.value.activeId = id
  }

  async function newConversation() {
    const state = current.value
    if (!state || state.creating || state.loading || state.deleting) return
    if (active.value && !active.value.turns.length && !active.value.draft.trim()) return
    const token = scope.value
    const id = uniqueId()
    state.creating = true
    state.error = ''
    try {
      await createApi(() => token).createConversation(id)
      state.conversations.push({ id, title: '新问答', updatedAt: Date.now(), turns: [], draft: '' })
      state.activeId = id
    } catch (error) { state.error = errorText(error) }
    finally { state.creating = false }
  }

  async function deleteConversation(id: string) {
    const state = current.value
    const token = scope.value
    const conversation = state?.conversations.find(item => item.id === id)
    if (!state || !conversation || loading.value || isPending(conversation)) return false
    state.deleting = true
    state.error = ''
    try {
      await createApi(() => token).deleteConversation(id)
      state.conversations = state.conversations.filter(item => item.id !== id)
      if (state.activeId === id) {
        state.activeId = [...state.conversations].sort((a, b) => b.updatedAt - a.updatedAt)[0]?.id ?? null
      }
    } catch (error) {
      state.error = errorText(error)
      return false
    } finally { state.deleting = false }
    if (scope.value === token && !state.activeId) await newConversation()
    return true
  }

  async function refresh(importOld = false) {
    const token = scope.value
    const state = current.value
    if (!state || state.loading || state.inFlight || state.creating || state.deleting) return
    state.loading = true
    state.error = ''
    try {
      if (importOld) await importLegacy(token).catch(error => { state.error = `旧记录导入失败：${errorText(error)}` })
      const records = await createApi(() => token).conversations()
      const drafts = new Map(state.conversations.map(item => [item.id, item.draft]))
      const previousTurns = new Map(state.conversations.flatMap(item => item.turns.map(turn => [turn.id, turn] as const)))
      for (const item of records) {
        for (const turn of item.turns) {
          if (!stopping.has(turn.id)) continue
          if (turn.status === 'pending') turn.result = previousTurns.get(turn.id)?.result ?? turn.result
          else stopping.delete(turn.id)
        }
      }
      state.conversations = records.map(item => fromRecord(item, drafts.get(item.id)))
      if (!state.conversations.some(item => item.id === state.activeId)) state.activeId = state.conversations[0]?.id ?? null
    } catch (error) { state.error = errorText(error) }
    finally { state.loading = false }
    if (scope.value === token && !state.conversations.length && !state.error) await newConversation()
  }

  watch(() => session.token, async token => {
    scope.value = token
    if (!scopes.has(token)) scopes.set(token, { activeId: null, conversations: [], loading: false, creating: false, deleting: false, inFlight: 0, error: '' })
    await refresh(true)
  }, { immediate: true })

  async function send() {
    const conversation = active.value
    const state = current.value
    const token = scope.value
    const message = conversation?.draft.trim()
    if (!state || !conversation || !message || isPending(conversation) || state.loading || state.deleting) return
    const turnId = uniqueId()
    const turn: ChatTurnRecord = { id: turnId, question: message, status: 'pending', result: null, error: null, source: 'server' }
    conversation.turns.push(turn)
    const record = conversation.turns[conversation.turns.length - 1]
    conversation.draft = ''
    if (conversation.turns.length === 1) conversation.title = message.slice(0, 80)
    conversation.updatedAt = Date.now()
    state.inFlight++
    const controller = markRaw(new AbortController())
    streaming.set(turnId, { controller, stage: '正在连接模型…' })
    const stream = streaming.get(turnId)!
    const partial = () => (record.result ??= { answer: '', tool_calls: [], step_limit_reached: false })
    try {
      record.result = await createApi(() => token).chatStream(message, conversation.id, turnId, controller.signal, ({ event, data }) => {
        if (event === 'meta') stream.stage = '正在查询并生成回答…'
        else if (event === 'delta') { partial().answer += data.text; stream.stage = '正在生成回答…' }
        else if (event === 'reset') partial().answer = ''
        else if (event === 'tool_start') stream.stage = `正在执行 ${data.tools.join('、')}…`
        else if (event === 'tool_result') { partial().tool_calls.push(data); stream.stage = '正在整理查询结果…' }
      })
      record.status = 'completed'
    } catch (error) {
      record.status = controller.signal.aborted ? 'cancelled' : 'failed'
      record.error = controller.signal.aborted ? '已停止生成。' : errorText(error)
    } finally {
      streaming.delete(turnId)
      state.inFlight--
      conversation.updatedAt = Date.now()
      if (scope.value === token) void refresh()
    }
  }

  function stop() {
    if (!activeStream.value || activeStream.value.controller.signal.aborted) return
    if (pendingTurn.value) stopping.add(pendingTurn.value.id)
    activeStream.value.stage = '正在停止…'
    activeStream.value.controller.abort()
  }

  return { active, activeId, history, busy, canStop, progress, draft, loading, historyError, isPending, select, newConversation, deleteConversation, send, stop, refresh }
})
