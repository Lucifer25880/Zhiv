export type DeviceStatus = 'online' | 'offline' | 'unknown'

export interface DeviceInput {
  code: string
  name: string
  workshop: string
  status: DeviceStatus
  source?: 'manual' | 'simulated'
}

export interface Device extends Omit<DeviceInput, 'source'> {
  source: 'manual' | 'simulated' | 'metropt' | 'uconn' | 'external'
  source_ref: string | null
  id: number
  display_name: string
  created_at: string
  updated_at: string
}

export interface DevicePage {
  items: Device[]
  next_cursor: number | null
  has_more: boolean
  total: number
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
  auth_required: boolean
}

export type ChatModel = string
export type ProviderId = 'bailian' | 'openai' | 'deepseek' | 'anthropic'
export interface TokenPrice { input_usd: number | string; output_usd: number | string; cached_input_usd: number | string | null }
export interface RoutingSettings {
  enabled: boolean
  fast_provider: ProviderId
  fast_model: string
  fast_supports_tools: boolean
  fast_context_window: number | null
  primary_price: TokenPrice | null
  fast_price: TokenPrice | null
  request_token_limit: number
  daily_token_limit: number
  fast_key_configured?: boolean
  fast_api_key?: string
}
export interface UsageSummary { day: string; calls: number; input_tokens: number; output_tokens: number; cached_tokens: number; budget_tokens: number; cost_usd: string | null; unknown_cost_calls: number; p95_ms: number | null; p95_ttft_ms: number | null }
export type EmbeddingModel = 'text-embedding-v4' | 'text-embedding-v3' | 'qwen3.7-text-embedding'
export interface ModelSettings {
  chat_model: ChatModel | null
  embedding_model: EmbeddingModel
  embedding_models: EmbeddingModel[]
  key_configured: boolean
  base_url: string
  chat_models: ChatModel[]
  embedding_dimensions: number
  provider: ProviderId
  providers: Record<ProviderId, string>
  provider_urls: Record<ProviderId, string>
  embedding_key_configured: boolean
}
export interface ModelCredential {
  provider: ProviderId
  api_key?: string
  use_saved_key?: boolean
}
export interface ModelSettingsInput extends ModelCredential {
  chat_model: ChatModel
  embedding_model: EmbeddingModel
  embedding_api_key?: string
}
export interface ChatResult {
  answer: string
  tool_calls: { call_id: string; tool_name: string; ok: boolean; error: string | null; device_code: string | null; elapsed_ms: number; approval?: ToolApproval | null }[]
  step_limit_reached: boolean
  metrics?: { route: string; models: string[]; calls: number; input_tokens: number; output_tokens: number; cached_tokens: number; unknown_usage_calls: number; budget_tokens: number; cost_usd: string | null; ttft_ms: number | null; elapsed_ms: number; cache_hit: boolean } | null
}
export interface ToolApproval { id: string; tool_name: string; arguments: Record<string, unknown>; status: string; expires_at: string; result: Record<string, unknown> | null }
export interface SecurityEvent { event: string; request_id: string; tool_name: string | null; details: Record<string, unknown>; created_at: string }
export type ChatStreamEvent =
  | { event: 'meta'; data: { conversation_id: string | null; turn_id: string | null } }
  | { event: 'delta'; data: { text: string } }
  | { event: 'reset'; data: Record<string, never> }
  | { event: 'tool_start'; data: { tools: string[] } }
  | { event: 'tool_result'; data: ChatResult['tool_calls'][number] }
  | { event: 'done'; data: ChatResult }
  | { event: 'error'; data: { code: string; message: string } }
export interface ChatTurnRecord {
  id: string
  question: string
  status: 'pending' | 'completed' | 'failed' | 'cancelled'
  result: ChatResult | null
  error: string | null
  source: string
}
export interface ChatConversationRecord {
  id: string
  title: string
  updated_at: string
  turns: ChatTurnRecord[]
}
export interface ImportedConversation {
  id: string
  title: string
  updated_at: string
  turns: { question: string; result?: ChatResult; error?: string }[]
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

export interface DeviceTelemetry {
  status?: DeviceStatus
  source: Device['source']
  source_ref: string | null
  mode: string
  note: string
  points: { observed_at?: string; elapsed_hour?: number; samples: number; metrics: Record<string, { mean: number; min: number; max: number }> }[]
}

export const sourceNames = { manual: '手工台账', simulated: '模拟设备', metropt: 'MetroPT-3 历史', uconn: 'UConn 历史', external: 'API 接入' } as const

export interface DeviceDiagnosis {
  schema_version: 1
  mode: 'json_schema' | 'json_object' | 'prompt' | 'manual_review'
  report: {
    device_code: string
    severity: 'low' | 'medium' | 'high' | 'unknown'
    probable_cause: string | null
    confidence: number
    evidence_ids: string[]
    next_action: string
  }
  work_order: {
    device_code: string
    title: string
    priority: 'low' | 'medium' | 'high'
    description: string
  }
  evidence: Record<string, DeviceTelemetry['points'][number]>
}
