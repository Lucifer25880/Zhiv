<script setup lang="ts">
import { ref, watch } from 'vue'
import { RefreshCw, Route, Save } from '@lucide/vue'
import { ApiError, createApi } from './api'
import { useSession } from './session'
import type { ModelSettings, RoutingSettings, TokenPrice, UsageSummary } from './types'

const props = defineProps<{ settings: ModelSettings | null }>()
const api = createApi(() => useSession().token)
const config = ref<RoutingSettings | null>(null)
const draftKey = ref('')
const usage = ref<UsageSummary | null>(null)
const busy = ref(false)
const message = ref('')
const primary = ref(['', '', ''])
const fast = ref(['', '', ''])
function prices(value: TokenPrice | null) { return value ? [String(value.input_usd), String(value.output_usd), value.cached_input_usd == null ? '' : String(value.cached_input_usd)] : ['', '', ''] }
function parse(values: string[]): TokenPrice | null {
  if (values.every(value => value === '')) return null
  if (values[0] === '' || values[1] === '') throw Error('请同时填写输入和输出单价')
  return { input_usd: values[0], output_usd: values[1], cached_input_usd: values[2] || null }
}
async function load() {
  busy.value = true; message.value = ''
  try {
    const [settings, stats] = await Promise.all([api.routingSettings(), api.modelUsage()])
    config.value = settings; usage.value = stats; draftKey.value = ''
    if (!settings.fast_model && props.settings) config.value.fast_provider = props.settings.provider
    primary.value = prices(settings.primary_price); fast.value = prices(settings.fast_price)
  } catch (error) { message.value = error instanceof ApiError ? error.message : '读取配置失败' }
  finally { busy.value = false }
}
async function save() {
  if (!config.value) return
  busy.value = true; message.value = ''
  try {
    const { fast_key_configured, fast_api_key, ...settings } = config.value
    config.value = await api.saveRouting({ ...settings, primary_price: parse(primary.value), fast_price: parse(fast.value), ...(draftKey.value.trim() ? { fast_api_key: draftKey.value.trim() } : {}) })
    draftKey.value = ''; message.value = '配置已保存'
  } catch (error) { message.value = error instanceof Error ? error.message : '保存失败' }
  finally { busy.value = false }
}
watch(() => props.settings, () => { void load() }, { immediate: true })
</script>

<template>
  <section class="registry model-info routing-panel">
    <div class="info-title"><span class="info-icon"><Route :size="19"/></span><h2>模型路由与用量</h2><button type="button" class="button button-secondary" :disabled="busy" @click="load"><RefreshCw :size="15"/>刷新</button></div>
    <div v-if="usage" class="routing-stats"><div><small>今日问答模型调用</small><strong>{{ usage.calls }}</strong></div><div><small>输入 / 输出 Token</small><strong>{{ usage.input_tokens }} / {{ usage.output_tokens }}</strong></div><div><small>已缓存输入 Token</small><strong>{{ usage.cached_tokens }}</strong></div><div><small>今日问答估算费用</small><strong>{{ usage.cost_usd == null ? '费用未知' : `$${Number(usage.cost_usd).toFixed(6)}` }}</strong></div><div><small>P95 调用耗时</small><strong>{{ usage.p95_ms == null ? '—' : `${usage.p95_ms} ms` }}</strong></div><div><small>P95 首文本耗时</small><strong>{{ usage.p95_ttft_ms == null ? '—' : `${usage.p95_ttft_ms} ms` }}</strong></div><div><small>预算计数 Token</small><strong>{{ usage.budget_tokens }}</strong></div></div>
    <details v-if="config" class="telemetry-history"><summary>路由、价格与预算设置</summary>
      <form class="settings-fields" @submit.prevent="save">
        <label class="field"><span><input v-model="config.enabled" type="checkbox"/> 启用快速模型路由</span><small>简单问候和明确的设备数量查询使用快速模型，其他问题使用主模型。</small></label>
        <template v-if="config.enabled">
          <label class="field"><span>快速模型服务商</span><select v-model="config.fast_provider" @change="draftKey = ''; config.fast_key_configured = false"><option v-for="(label, id) in settings?.providers" :key="id" :value="id">{{ label }}</option></select></label>
          <label class="field"><span>快速模型 ID</span><input v-model="config.fast_model" required maxlength="160" placeholder="输入该服务商的模型 ID"/></label>
          <label v-if="config.fast_provider !== settings?.provider" class="field"><span>快速模型 API Key</span><input v-model="draftKey" type="password" autocomplete="new-password" :required="!config.fast_key_configured" :placeholder="config.fast_key_configured ? '已配置，留空沿用' : '输入此服务商的密钥'"/></label>
          <label class="field"><span><input v-model="config.fast_supports_tools" type="checkbox"/> 快速模型支持工具调用</span></label>
          <label class="field"><span>快速模型上下文窗口（可选）</span><input v-model.number="config.fast_context_window" type="number" min="2048" max="2000000" placeholder="Token" @change="config.fast_context_window = config.fast_context_window || null"/></label>
        </template>
        <div class="routing-price"><strong>主模型单价（美元 / 百万 Token）</strong><div class="routing-fields"><label class="field"><span>输入</span><input v-model="primary[0]" type="number" min="0" step="any" placeholder="未配置"/></label><label class="field"><span>输出</span><input v-model="primary[1]" type="number" min="0" step="any" placeholder="未配置"/></label><label class="field"><span>缓存输入</span><input v-model="primary[2]" type="number" min="0" step="any" placeholder="可选"/></label></div></div>
        <div v-if="config.enabled" class="routing-price"><strong>快速模型单价（美元 / 百万 Token）</strong><div class="routing-fields"><label class="field"><span>输入</span><input v-model="fast[0]" type="number" min="0" step="any" placeholder="未配置"/></label><label class="field"><span>输出</span><input v-model="fast[1]" type="number" min="0" step="any" placeholder="未配置"/></label><label class="field"><span>缓存输入</span><input v-model="fast[2]" type="number" min="0" step="any" placeholder="可选"/></label></div></div>
        <div class="routing-fields"><label class="field"><span>单次 Token 预算</span><input v-model.number="config.request_token_limit" type="number" min="2048" max="2000000" required/></label><label class="field"><span>每日 Token 预算（0 不限）</span><input v-model.number="config.daily_token_limit" type="number" min="0" max="2000000000" required/></label></div>
        <p v-if="message" role="status">{{ message }}</p><button type="submit" class="button button-primary" :disabled="busy || !settings?.key_configured"><Save :size="16"/>保存路由设置</button>
      </form>
    </details>
  </section>
</template>
