export type DeviceStatus = 'online' | 'offline' | 'unknown'

export interface DeviceInput {
  code: string
  name: string
  workshop: string
  status: DeviceStatus
}

export interface Device extends DeviceInput {
  id: number
  display_name: string
  created_at: string
  updated_at: string
}

export interface DevicePage {
  items: Device[]
  next_cursor: number | null
  has_more: boolean
}

export interface DeviceQuery {
  limit: number
  cursor?: number | null
  q?: string
  workshop?: string
}

export interface Health {
  status: 'ok' | 'degraded'
  checks: { name: string; status: 'ok' | 'unavailable' | 'not_configured'; detail?: string | null }[]
}

export type ChatModel = 'qwen-plus' | 'qwen-flash'
export interface ModelSettings {
  chat_model: ChatModel
  embedding_model: 'text-embedding-v4'
  key_configured: boolean
  base_url: string
  chat_models: ChatModel[]
  embedding_dimensions: number
}
export interface ModelSettingsInput {
  api_key?: string
  chat_model: ChatModel
  embedding_model: 'text-embedding-v4'
}
export interface ModelCheck {
  ok: boolean
  model: string
  tokens: number | null
  dimensions: number | null
  http_status: number | null
  error: string | null
}
export interface ModelConnectionTest {
  chat: ModelCheck
  embedding: ModelCheck
}

export const statusNames: Record<DeviceStatus, string> = {
  online: '在线',
  offline: '离线',
  unknown: '未知',
}
