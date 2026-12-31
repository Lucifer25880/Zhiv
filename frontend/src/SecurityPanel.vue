<script setup lang="ts">
import { ref } from 'vue'
import { ShieldCheck, RefreshCw } from '@lucide/vue'
import { createApi } from './api'
import { useSession } from './session'
import type { SecurityEvent } from './types'

const api = createApi(() => useSession().token)
const events = ref<SecurityEvent[]>([])
const busy = ref(false)
const error = ref('')
const labels: Record<string, string> = { input_signal: '可疑输入', input_redacted: '输入脱敏', output_redacted: '输出脱敏', untrusted_content_signal: '外部内容风险特征', tool_call: '工具调用', approval_requested: '请求操作确认', approval_claimed: '确认执行', approval_rejected: '取消操作', approval_finished: '操作结果' }
async function load() {
  if (busy.value) return
  busy.value = true; error.value = ''
  try { events.value = await api.securityEvents() }
  catch (reason) { error.value = reason instanceof Error ? reason.message : '读取失败' }
  finally { busy.value = false }
}
</script>
<template>
  <section class="registry model-info routing-panel">
    <div class="info-title"><span class="info-icon"><ShieldCheck :size="19"/></span><h2>安全审计</h2></div>
    <details class="telemetry-history" @toggle="load">
      <summary>查看最近安全事件</summary>
      <button class="button button-secondary" type="button" :disabled="busy" @click="load"><RefreshCw :size="15"/>刷新</button>
      <p v-if="error" role="alert">{{ error }}</p>
      <p v-else-if="!events.length">{{ busy ? '正在读取…' : '暂无安全事件' }}</p>
      <div v-for="(event, index) in events.slice(0, 20)" :key="index" class="chat-tool-row"><span><strong>{{ labels[event.event] || event.event }}</strong><small> {{ event.tool_name || '' }} {{ event.details.outcome || event.details.status || '' }}</small></span><small>{{ new Date(event.created_at).toLocaleString('zh-CN') }}</small></div>
    </details>
  </section>
</template>
