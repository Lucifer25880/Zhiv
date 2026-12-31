import type { ChatConversationRecord, ChatResult, ChatStreamEvent, Device, DeviceDiagnosis, DeviceInput, DevicePage, DeviceQuery, DeviceTelemetry, Health, ImportedConversation, ModelConnectionTest, ModelCredential, ModelSettings, ModelSettingsInput, RoutingSettings, UsageSummary, ToolApproval, SecurityEvent } from './types'

interface ErrorBody {
  code?: string
  message?: string
  request_id?: string
}

export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string, message: string, readonly requestId?: string) {
    super(message)
  }
}

export function createApi(token: () => string) {
  async function requestRaw(path: string, init: RequestInit = {}): Promise<Response> {
    const headers = new Headers(init.headers)
    const key = token()
    if (key) headers.set('Authorization', `Bearer ${key}`)
    if (init.body) headers.set('Content-Type', 'application/json')

    const response = await fetch(`/api/v1${path}`, { ...init, headers })
    if (!response.ok) {
      const body = await response.json().catch(() => ({})) as ErrorBody
      throw new ApiError(response.status, body.code || `HTTP_${response.status}`,
        body.message || `请求失败 (${response.status})`, body.request_id)
    }
    return response
  }

  async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const response = await requestRaw(path, init)
    if (response.status === 204) return undefined as T
    return await response.json() as T
  }

  return {
    list(query: DeviceQuery, signal?: AbortSignal) {
      const params = new URLSearchParams({ limit: String(query.limit) })
      if (query.cursor != null) params.set('cursor', String(query.cursor))
      if (query.q) params.set('q', query.q)
      if (query.workshop) params.set('workshop', query.workshop)
      return request<DevicePage>(`/devices?${params}`, { signal })
    },
    get(id: number, signal?: AbortSignal) { return request<Device>(`/devices/${id}`, { signal }) },
    telemetry(id: number, signal?: AbortSignal) { return request<DeviceTelemetry>(`/devices/${id}/telemetry`, { signal }) },
    diagnose(id: number, observation: string, signal?: AbortSignal) {
      return request<DeviceDiagnosis>(`/devices/${id}/diagnosis`, {
        method: 'POST', body: JSON.stringify({ observation }), signal,
      })
    },
    create(payload: DeviceInput) {
      return request<Device>('/devices', { method: 'POST', body: JSON.stringify(payload) })
    },
    discover(signal?: AbortSignal) { return request<DeviceInput[]>('/devices/discovery', { signal }) },
    enroll(code: string) { return request<Device>('/devices/enroll', { method: 'POST', body: JSON.stringify({ code }) }) },
    update(id: number, payload: Omit<DeviceInput, 'code' | 'source'>) {
      return request<Device>(`/devices/${id}`, { method: 'PATCH', body: JSON.stringify(payload) })
    },
    remove(id: number) { return request<void>(`/devices/${id}`, { method: 'DELETE' }) },
    modelSettings(signal?: AbortSignal) { return request<ModelSettings>('/model-settings', { signal }) },
    routingSettings() { return request<RoutingSettings>('/model-settings/routing') },
    saveRouting(payload: RoutingSettings) { return request<RoutingSettings>('/model-settings/routing', { method: 'PUT', body: JSON.stringify(payload) }) },
    modelUsage() { return request<UsageSummary>('/model-settings/usage') },
    modelCatalog(payload: ModelCredential, signal?: AbortSignal) {
      return request<{ models: string[] }>('/model-settings/models', { method: 'POST', body: JSON.stringify(payload), signal })
    },
    chat(message: string, conversation_id: string, turn_id: string) {
      return request<ChatResult>('/chat', { method: 'POST', body: JSON.stringify({ message, conversation_id, turn_id }) })
    },
    async chatStream(message: string, conversation_id: string, turn_id: string, signal: AbortSignal, onEvent: (event: ChatStreamEvent) => void): Promise<ChatResult> {
      const response = await requestRaw('/chat/stream', {
        method: 'POST', headers: { Accept: 'text/event-stream' },
        body: JSON.stringify({ message, conversation_id, turn_id }), signal,
      })
      if (!response.body || !response.headers.get('content-type')?.includes('text/event-stream')) throw new Error('服务未返回事件流')
      const reader = response.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''
      try {
        while (true) {
          const { value, done } = await reader.read()
          buffer += decoder.decode(value, { stream: !done })
          let separator = /\r?\n\r?\n/.exec(buffer)
          while (separator) {
            const frame = buffer.slice(0, separator.index)
            buffer = buffer.slice(separator.index + separator[0].length)
            const lines = frame.split(/\r?\n/)
            const event = lines.find(line => line.startsWith('event:'))?.slice(6).trim()
            const data = lines.filter(line => line.startsWith('data:')).map(line => line.slice(5).replace(/^ /, '')).join('\n')
            if (event && data) {
              const message = { event, data: JSON.parse(data) } as ChatStreamEvent
              onEvent(message)
              if (message.event === 'done') return message.data
              if (message.event === 'error') throw new ApiError(503, message.data.code, message.data.message)
            }
            separator = /\r?\n\r?\n/.exec(buffer)
          }
          if (done) throw new ApiError(503, 'INCOMPLETE_STREAM', '回答连接中断，内容可能不完整。')
        }
      } finally {
        await reader.cancel().catch(() => undefined)
        reader.releaseLock()
      }
    },
    conversations() { return request<ChatConversationRecord[]>('/chat/conversations') },
    decideApproval(id: string, decision: 'approve' | 'reject') { return request<ToolApproval>(`/chat/approvals/${id}`, { method: 'PUT', body: JSON.stringify({ decision }) }) },
    securityEvents() { return request<SecurityEvent[]>('/chat/security-events') },
    deleteConversation(id: string) { return request<void>(`/chat/conversations/${id}`, { method: 'DELETE' }) },
    createConversation(id: string) { return request<void>(`/chat/conversations/${id}`, { method: 'PUT' }) },
    importConversations(conversations: ImportedConversation[]) {
      return request<void>('/chat/conversations/import', { method: 'POST', body: JSON.stringify({ conversations }) })
    },
    saveModelSettings(payload: ModelSettingsInput) {
      return request<ModelSettings>('/model-settings', { method: 'PUT', body: JSON.stringify(payload) })
    },
    clearModelSettings() { return request<void>('/model-settings', { method: 'DELETE' }) },
    testModelSettings(payload: ModelSettingsInput) {
      return request<ModelConnectionTest>('/model-settings/test', { method: 'POST', body: JSON.stringify(payload) })
    },
    async health(signal?: AbortSignal): Promise<Health> {
      // 503 的响应也包含真实依赖状态。
      const response = await fetch('/api/v1/health/ready', { signal })
      if (response.ok || response.status === 503) return await response.json() as Health
      throw new Error('无法获取服务状态')
    },
  }
}
