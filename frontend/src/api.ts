import type { ChatConversationRecord, ChatResult, Device, DeviceDiagnosis, DeviceInput, DevicePage, DeviceQuery, DeviceTelemetry, Health, ImportedConversation, ModelConnectionTest, ModelCredential, ModelSettings, ModelSettingsInput } from './types'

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
  async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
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
    modelCatalog(payload: ModelCredential, signal?: AbortSignal) {
      return request<{ models: string[] }>('/model-settings/models', { method: 'POST', body: JSON.stringify(payload), signal })
    },
    chat(message: string, conversation_id: string, turn_id: string) {
      return request<ChatResult>('/chat', { method: 'POST', body: JSON.stringify({ message, conversation_id, turn_id }) })
    },
    conversations() { return request<ChatConversationRecord[]>('/chat/conversations') },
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
