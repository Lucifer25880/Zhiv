<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ArrowUpRight, CheckCircle2, ChevronDown, CircleAlert, Cpu, KeyRound, LoaderCircle, Plug, RefreshCw, Save, Search, X } from '@lucide/vue'
import { ApiError, createApi } from './api'
import { useSession } from './session'
import type { ChatModel, EmbeddingModel, ModelConnectionTest, ModelCredential, ModelSettings, ModelSettingsInput } from './types'

const session = useSession()
const api = createApi(() => session.token)
const settings = ref<ModelSettings | null>(null)
const keyDraft = ref('')
const replacing = ref(false)
const chatModel = ref<ChatModel>('')
const embeddingModel = ref<EmbeddingModel>('text-embedding-v4')
const catalog = ref<string[]>([])
const catalogSearch = ref('')
const catalogLoading = ref(false)
const catalogError = ref('')
const modelDialog = ref<HTMLDialogElement | null>(null)
const modalSelection = ref('')
const connection = ref<ModelConnectionTest | null>(null)
const loading = ref(true)
const busy = ref<'save' | 'test' | 'clear' | null>(null)
const error = ref('')
const notice = ref('')
let loadController: AbortController | undefined
let catalogController: AbortController | undefined

const useSaved = computed(() => Boolean(settings.value?.key_configured && !replacing.value))
const hasCredential = computed(() => useSaved.value || Boolean(keyDraft.value.trim()))
const canSubmit = computed(() => Boolean(settings.value && hasCredential.value && chatModel.value.trim()) && !busy.value && !loading.value)
const filteredModels = computed(() => {
  const query = catalogSearch.value.trim().toLowerCase()
  return catalog.value.filter(model => model.toLowerCase().includes(query))
})

function openModelDialog() {
  modalSelection.value = chatModel.value
  catalogSearch.value = ''
  modelDialog.value?.showModal()
}

function confirmModel() {
  if (!modalSelection.value.trim()) return
  chatModel.value = modalSelection.value.trim()
  modelDialog.value?.close()
}

function credential(): ModelCredential {
  return useSaved.value ? { use_saved_key: true } : { api_key: keyDraft.value.trim() }
}

function clearCatalog() {
  catalogController?.abort()
  catalog.value = []
  catalogSearch.value = ''
  catalogError.value = ''
  catalogLoading.value = false
}

async function fetchModels() {
  if (!hasCredential.value || busy.value || catalogLoading.value) return
  catalogController?.abort()
  const controller = new AbortController()
  catalogController = controller
  catalogLoading.value = true
  catalogError.value = ''
  try {
    const data = await api.modelCatalog(credential(), controller.signal)
    if (!controller.signal.aborted) catalog.value = data.models
  } catch (value) {
    if (!controller.signal.aborted) catalogError.value = messageOf(value)
  } finally {
    if (catalogController === controller) catalogLoading.value = false
  }
}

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
    chatModel.value = data.chat_model || ''
    embeddingModel.value = data.embedding_model
    keyDraft.value = ''
    replacing.value = !data.key_configured
    connection.value = null
    clearCatalog()
    if (data.key_configured) void fetchModels()
  } catch (value) {
    if (!controller.signal.aborted) error.value = messageOf(value)
  } finally {
    if (loadController === controller) loading.value = false
  }
}

function payload(): ModelSettingsInput {
  return { chat_model: chatModel.value, embedding_model: embeddingModel.value, ...credential() }
}

async function save() {
  if (!canSubmit.value) return
  busy.value = 'save'; error.value = ''; notice.value = ''
  try {
    settings.value = await api.saveModelSettings(payload())
    keyDraft.value = ''
    replacing.value = false
    notice.value = '模型配置已保存。'
  } catch (value) { error.value = messageOf(value) }
  finally { busy.value = null }
}

async function clearSettings() {
  if (busy.value) return
  busy.value = 'clear'; error.value = ''; notice.value = ''
  try {
    await api.clearModelSettings()
    await load()
    notice.value = '密钥已清除。'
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

watch([chatModel, embeddingModel, keyDraft], () => { connection.value = null })
watch(keyDraft, () => { if (replacing.value) clearCatalog() })
watch(() => session.token, () => { void load() })
onMounted(() => { void load() })
onBeforeUnmount(() => { loadController?.abort(); catalogController?.abort(); keyDraft.value = '' })
</script>

<template>
  <section class="model-settings-page">
    <div class="page-heading">
      <div><h1>模型配置</h1><p>管理对话模型与向量服务。</p></div>
    </div>
    <div v-if="loading" class="registry table-state" role="status"><LoaderCircle class="spin" :size="26"/><p>正在读取配置…</p></div>
    <div v-else class="model-layout">
      <form class="model-panel registry" @submit.prevent="save">
        <div class="model-panel-header">
          <div class="model-provider-icon"><Cpu :size="23"/></div>
          <div><h2>阿里云百炼</h2><p>OpenAI 兼容接口 · 中国内地</p></div>
          <span class="status" :class="settings?.key_configured ? 'status-online' : 'status-unknown'"><i/>{{ settings?.key_configured ? '密钥已配置' : '未配置密钥' }}</span>
        </div>
        <div class="model-panel-body"><div class="settings-section-heading"><KeyRound :size="17"/><h3>服务凭据</h3></div><div class="settings-fields">
          <label class="field">
            <span>API Key</span>
            <div class="model-key-row">
              <input v-if="useSaved" type="password" value="saved-credential" aria-label="已保存的 API Key" readonly class="model-readonly"/>
              <input v-else v-model="keyDraft" type="password" autocomplete="new-password" required :disabled="Boolean(busy)" placeholder="请输入百炼 API Key"/>
              <button v-if="settings?.key_configured" type="button" class="button button-secondary" :disabled="Boolean(busy)" @click="replacing = !replacing; keyDraft = ''; clearCatalog(); if (!replacing) fetchModels()">{{ useSaved ? '更换密钥' : '取消更换' }}</button>
            </div>
          </label>
          <label class="field">
            <span>服务地址</span>
            <input :value="settings?.base_url || 'https://dashscope.aliyuncs.com/compatible-mode/v1'" readonly class="model-readonly"/>
          </label>
          </div><div class="settings-section-heading"><Cpu :size="17"/><h3>模型选择</h3></div><div class="settings-fields">
          <div class="field">
            <div class="model-list-heading"><label for="model-id">对话模型</label><button type="button" class="button button-secondary" :disabled="!hasCredential || Boolean(busy) || catalogLoading" @click="fetchModels"><LoaderCircle v-if="catalogLoading" class="spin" :size="15"/><RefreshCw v-else :size="15"/>获取模型列表</button></div>
            <button id="model-id" type="button" class="model-picker-trigger" :disabled="Boolean(busy) || !hasCredential" @click="openModelDialog"><span>{{ chatModel }}</span><ChevronDown :size="18"/></button>
            <small v-if="hasCredential && !catalog.length && !catalogLoading">可手动输入模型 ID，或获取当前百炼模型目录。</small>
            <small v-if="catalogError" class="result-bad">{{ catalogError }}</small>
          </div>
          <label class="field">
            <span>向量模型</span>
            <select v-model="embeddingModel" :disabled="!hasCredential || loading || Boolean(busy)"><option v-for="model in settings?.embedding_models || []" :key="model" :value="model">{{ model }}</option></select>
          </label>
          </div>
          <div v-if="error" class="model-feedback model-error" role="alert"><CircleAlert :size="18"/>{{ error }}</div>
          <div v-if="notice" class="model-feedback model-success" role="status"><CheckCircle2 :size="18"/>{{ notice }} <a href="#chat">前往运维问答</a></div>
        </div>
        <footer class="model-actions">
          <button v-if="settings?.key_configured" type="button" class="button button-secondary" :disabled="Boolean(busy)" @click="clearSettings">清除密钥</button>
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
          <div class="info-title"><span class="info-icon"><Plug :size="19"/></span><h2>连接测试</h2></div>
          <p>验证工具调用和向量编码能力。</p>
          <div v-if="connection" class="model-results" role="status">
            <div v-for="(result, name) in connection" :key="name" class="model-result">
              <CheckCircle2 v-if="result.ok" :size="20" class="result-ok"/><CircleAlert v-else :size="20" class="result-bad"/>
              <div><strong>{{ name === 'chat' ? '工具调用' : '向量编码' }}</strong><small>{{ result.model }} · {{ result.ok ? '通过' : result.error }}{{ result.http_status ? ` (HTTP ${result.http_status})` : '' }}</small><small v-if="result.tokens != null">{{ result.tokens }} Token{{ result.dimensions ? ` · ${result.dimensions} 维` : '' }}</small></div>
            </div>
          </div>
          <div v-else class="model-empty"><Plug :size="20"/><span>尚未执行本次连接测试</span></div>
        </section>
        <section class="registry model-info">
          <div class="info-title"><span class="info-icon"><ArrowUpRight :size="19"/></span><h2>账户与额度</h2></div>
          <p>前往阿里云管理账户与用量。</p>
          <a class="model-external" href="https://billing.aliyun.com/" target="_blank" rel="noopener noreferrer">费用与成本 <ArrowUpRight :size="15"/></a>
          <a class="model-external" href="https://bailian.console.aliyun.com/" target="_blank" rel="noopener noreferrer">百炼模型用量 <ArrowUpRight :size="15"/></a>
        </section>
      </aside>
    </div>
    <dialog ref="modelDialog" class="dialog model-picker-dialog" aria-labelledby="model-picker-title">
      <div class="dialog-body">
        <header class="dialog-header"><h2 id="model-picker-title">选择对话模型</h2><button type="button" class="icon-button" aria-label="关闭模型选择" @click="modelDialog?.close()"><X :size="20"/></button></header>
        <div class="model-picker-search"><label class="search-field model-search"><Search :size="17"/><input v-model="catalogSearch" type="search" placeholder="搜索模型 ID，如 qwen、deepseek" aria-label="搜索模型 ID"/></label>
          <button type="button" class="button button-secondary" :disabled="!hasCredential || catalogLoading" @click="fetchModels"><RefreshCw :size="15" :class="{spin: catalogLoading}"/>刷新</button>
        </div>
        <div v-if="catalog.length" class="model-picker-list" role="group" aria-label="可选模型">
          <button v-for="model in filteredModels" :key="model" type="button" class="model-picker-option" :class="{ 'model-picker-selected': model === modalSelection }" :aria-pressed="model === modalSelection" @click="modalSelection = model"><span>{{ model }}</span><CheckCircle2 v-if="model === modalSelection" :size="17"/></button>
          <p v-if="!filteredModels.length" class="model-picker-empty">未找到匹配的模型。</p>
        </div>
        <div v-else class="model-picker-empty">{{ catalogLoading ? '正在读取百炼模型目录…' : '暂未获取模型目录，可手动填写。' }}</div>
        <label class="field model-picker-manual"><span>模型 ID</span><input v-model="modalSelection" maxlength="160" aria-label="选中的模型 ID" placeholder="输入或选择模型 ID"/></label>
        <footer class="dialog-footer"><button class="button button-secondary" type="button" @click="modelDialog?.close()">取消</button><button class="button button-primary" type="button" :disabled="!modalSelection.trim()" @click="confirmModel">确认选择</button></footer>
      </div>
    </dialog>
  </section>
</template>
