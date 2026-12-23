<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ArrowUpRight, CheckCircle2, CircleAlert, Cpu, KeyRound, LoaderCircle, Plug, Save } from '@lucide/vue'
import { ApiError, createApi } from './api'
import { useSession } from './session'
import type { ChatModel, ModelConnectionTest, ModelSettings, ModelSettingsInput } from './types'

const session = useSession()
const api = createApi(() => session.token)
const settings = ref<ModelSettings | null>(null)
const keyDraft = ref('')
const chatModel = ref<ChatModel>('qwen-plus')
const connection = ref<ModelConnectionTest | null>(null)
const loading = ref(true)
const busy = ref<'save' | 'test' | null>(null)
const error = ref('')
const notice = ref('')
let loadController: AbortController | undefined

const canSubmit = computed(() => Boolean(settings.value && (settings.value.key_configured || keyDraft.value.trim())) && !busy.value && !loading.value)
const modelOptions = [
  { value: 'qwen-plus' as const, name: 'Qwen Plus', detail: '默认 · 故障诊断、运维问答、工具调用' },
  { value: 'qwen-flash' as const, name: 'Qwen Flash', detail: '快速 · 日常问答与低延迟工具调用' },
]

function messageOf(value: unknown) {
  if (value instanceof ApiError) return value.message
  return '连接服务失败，请稍后重试。'
}

async function load() {
  loadController?.abort()
  const controller = new AbortController()
  loadController = controller
  loading.value = true
  error.value = ''
  try {
    const data = await api.modelSettings(controller.signal)
    if (controller.signal.aborted) return
    settings.value = data
    chatModel.value = data.chat_model
    keyDraft.value = ''
    connection.value = null
  } catch (value) {
    if (!controller.signal.aborted) error.value = messageOf(value)
  } finally {
    if (loadController === controller) loading.value = false
  }
}

function payload(): ModelSettingsInput {
  return { chat_model: chatModel.value, embedding_model: 'text-embedding-v4', ...(keyDraft.value.trim() ? { api_key: keyDraft.value.trim() } : {}) }
}

async function save() {
  if (!canSubmit.value) return
  busy.value = 'save'; error.value = ''; notice.value = ''
  try {
    settings.value = await api.saveModelSettings(payload())
    keyDraft.value = ''
    notice.value = '模型配置已保存，新的问答将立即使用此配置。'
  } catch (value) { error.value = messageOf(value) }
  finally { busy.value = null }
}

async function test() {
  if (!canSubmit.value) return
  busy.value = 'test'; error.value = ''; notice.value = ''; connection.value = null
  try { connection.value = await api.testModelSettings(payload()) }
  catch (value) { error.value = messageOf(value) }
  finally { busy.value = null }
}

watch([chatModel, keyDraft], () => { connection.value = null })
watch(() => session.token, () => { void load() })
onMounted(() => { void load() })
onBeforeUnmount(() => { loadController?.abort(); keyDraft.value = '' })
</script>

<template>
  <section class="model-settings-page">
    <div class="page-heading">
      <div><h1>模型配置</h1><p>连接百炼模型服务，为运维问答和知识检索提供 AI 能力。</p></div>
    </div>
    <div v-if="loading" class="registry table-state" role="status"><LoaderCircle class="spin" :size="26"/><p>正在读取配置…</p></div>
    <div v-else class="model-layout">
      <form class="model-panel registry" @submit.prevent="save">
        <div class="model-panel-header">
          <div class="model-provider-icon"><Cpu :size="23"/></div>
          <div><h2>阿里云百炼</h2><p>OpenAI 兼容接口 · 中国内地</p></div>
          <span class="status" :class="settings?.key_configured ? 'status-online' : 'status-unknown'"><i/>{{ settings?.key_configured ? '密钥已配置' : '未配置密钥' }}</span>
        </div>
        <div class="model-panel-body">
          <label class="field">
            <span><KeyRound :size="15"/> API Key</span>
            <input v-model="keyDraft" type="password" autocomplete="new-password" :disabled="Boolean(busy)" :placeholder="settings?.key_configured ? '已保存，留空继续使用' : '输入百炼 API Key'"/>
            <small>密钥保存在服务端。输入框不会回显已经保存的密钥。</small>
          </label>
          <label class="field">
            <span>服务地址</span>
            <input :value="settings?.base_url || 'https://dashscope.aliyuncs.com/compatible-mode/v1'" readonly class="model-readonly"/>
          </label>
          <fieldset class="model-options" :disabled="Boolean(busy)">
            <legend>对话模型</legend>
            <label v-for="option in modelOptions" :key="option.value" class="model-option" :class="{ 'model-option-selected': chatModel === option.value }">
              <input v-model="chatModel" type="radio" name="chat-model" :value="option.value"/>
              <span><strong>{{ option.name }}</strong><small>{{ option.detail }}</small></span>
              <code>{{ option.value }}</code>
            </label>
          </fieldset>
          <label class="field">
            <span>向量模型</span>
            <input value="text-embedding-v4" readonly class="model-readonly"/>
            <small>1024 维向量 · 支持中文和英文知识检索</small>
          </label>
          <div v-if="error" class="model-feedback model-error" role="alert"><CircleAlert :size="18"/>{{ error }}</div>
          <div v-if="notice" class="model-feedback model-success" role="status"><CheckCircle2 :size="18"/>{{ notice }}</div>
        </div>
        <footer class="model-actions">
          <button type="button" class="button button-secondary" :disabled="!canSubmit" @click="test">
            <LoaderCircle v-if="busy === 'test'" :size="16" class="spin"/><Plug v-else :size="16"/>{{ busy === 'test' ? '验证中…' : '测试连接' }}
          </button>
          <button type="submit" class="button button-primary" :disabled="!canSubmit">
            <LoaderCircle v-if="busy === 'save'" :size="16" class="spin"/><Save v-else :size="16"/>{{ busy === 'save' ? '保存中…' : '保存配置' }}
          </button>
        </footer>
      </form>
      <aside class="model-aside">
        <section class="registry model-info">
          <h2>连接测试</h2>
          <p>验证对话模型的工具调用能力，并检查向量输出维度。测试会产生少量 Token 用量。</p>
          <div v-if="connection" class="model-results" role="status">
            <div v-for="(result, name) in connection" :key="name" class="model-result">
              <CheckCircle2 v-if="result.ok" :size="20" class="result-ok"/><CircleAlert v-else :size="20" class="result-bad"/>
              <div><strong>{{ name === 'chat' ? '工具调用' : '向量编码' }}</strong><small>{{ result.model }} · {{ result.ok ? '通过' : result.error }}{{ result.http_status ? ` (HTTP ${result.http_status})` : '' }}</small><small v-if="result.tokens != null">{{ result.tokens }} Token{{ result.dimensions ? ` · ${result.dimensions} 维` : '' }}</small></div>
            </div>
          </div>
          <div v-else class="model-empty"><Plug :size="20"/><span>尚未执行本次连接测试</span></div>
        </section>
        <section class="registry model-info">
          <h2>账户与额度</h2>
          <p>现金余额和免费额度由阿里云账户管理，登录官方控制台即可查看。</p>
          <a class="model-external" href="https://billing.aliyun.com/" target="_blank" rel="noopener noreferrer">费用与成本 <ArrowUpRight :size="15"/></a>
          <a class="model-external" href="https://bailian.console.aliyun.com/" target="_blank" rel="noopener noreferrer">百炼模型用量 <ArrowUpRight :size="15"/></a>
        </section>
      </aside>
    </div>
  </section>
</template>
