<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import {
  Activity, ArrowUpRight, BookOpen, CheckCircle2, ChevronLeft, ChevronRight,
  CircleAlert, Cpu, Database, HardDrive, KeyRound, Layers3, LoaderCircle, MessageSquare, Plus, RefreshCw, Search, Trash2, X, Wifi, WifiOff, CircleHelp,
} from '@lucide/vue'
import { ApiError, createApi } from './api'
import DeviceDialog from './DeviceDialog.vue'
import ModelSettings from './ModelSettings.vue'
import ChatPage from './ChatPage.vue'
import { useSession } from './session'
import { statusNames, sourceNames } from './types'
import type { Device, DeviceInput, DevicePage, Health } from './types'

const session = useSession()
const api = createApi(() => session.token)
const q = ref('')
const workshop = ref('')
const applied = ref({ q: '', workshop: '' })
const limit = ref(10)
const cursors = ref<(number | null)[]>([null])
const page = ref<DevicePage>({ items: [], next_cursor: null, has_more: false, total: 0 })
const loading = ref(true)
const listError = ref('')
const toast = ref('')
const ready = ref<Health | null>(null)
const healthLoading = ref(true)
const mode = ref<'create' | 'edit' | 'detail' | 'delete' | null>(null)
const selected = ref<Device | null>(null)
const busy = ref(false)
const dialogError = ref('')
const tokenDialog = ref<HTMLDialogElement | null>(null)
const tokenDraft = ref('')
const modelPage = ref(window.location.hash === '#models')
const chatPage = ref(window.location.hash === '#chat')
let listController: AbortController | undefined
let healthController: AbortController | undefined
let detailController: AbortController | undefined
let toastTimer: ReturnType<typeof setTimeout> | undefined
let liveTimer: ReturnType<typeof setInterval> | undefined
let liveController: AbortController | undefined

const pageNumber = computed(() => cursors.value.length)
const totalPages = computed(() => Math.ceil(page.value.total / limit.value))
const items = computed(() => page.value.items)
const counts = computed(() => ({
  online: items.value.filter(item => item.status === 'online').length,
  offline: items.value.filter(item => item.status === 'offline').length,
  unknown: items.value.filter(item => item.status === 'unknown').length,
}))
const filtered = computed(() => Boolean(applied.value.q || applied.value.workshop))
const healthLabel = computed(() => healthLoading.value ? '正在检测' : ready.value?.status === 'ok' ? '服务可用' : ready.value ? '依赖异常' : '连接失败')
const healthClass = computed(() => healthLoading.value ? 'pending' : ready.value?.status === 'ok' ? 'good' : 'bad')

function errorText(error: unknown) {
  if (error instanceof ApiError) return `${error.message}${error.requestId ? `（请求 ID ${error.requestId}）` : ''}`
  return '无法访问服务，请检查连接后重试。'
}

function notify(message: string) {
  toast.value = message
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { toast.value = '' }, 4500)
}

async function load(targetCursors = cursors.value, allowEmptyPrevious = false): Promise<void> {
  liveController?.abort()
  detailController?.abort()
  listController?.abort()
  const controller = new AbortController()
  listController = controller
  loading.value = true
  listError.value = ''
  try {
    const result = await api.list({ limit: limit.value, cursor: targetCursors.at(-1), ...applied.value }, controller.signal)
    if (controller.signal.aborted) return
    if (allowEmptyPrevious && !result.items.length && targetCursors.length > 1) {
      await load(targetCursors.slice(0, -1), true)
      return
    }
    page.value = result
    cursors.value = targetCursors
  } catch (error) {
    if (!controller.signal.aborted) {
      listError.value = errorText(error)
      page.value = { items: [], next_cursor: null, has_more: false, total: 0 }
      cursors.value = targetCursors
    }
  } finally {
    if (listController === controller) loading.value = false
  }
}

async function refreshLivePage() {
  if (modelPage.value || chatPage.value || loading.value || busy.value || mode.value || document.hidden || liveController) return
  const controller = new AbortController()
  liveController = controller
  try {
    const result = await api.list({ limit: limit.value, cursor: cursors.value.at(-1), ...applied.value }, controller.signal)
    if (!controller.signal.aborted && !modelPage.value && !chatPage.value && !mode.value) {
      if (!result.items.length && cursors.value.length > 1) await load(cursors.value.slice(0, -1), true)
      else page.value = result
    }
  } catch { /* Keep the last visible page during temporary connectivity failures. */ }
  finally { if (liveController === controller) liveController = undefined }
}

async function refreshHealth() {
  healthController?.abort()
  const controller = new AbortController()
  healthController = controller
  healthLoading.value = true
  try { ready.value = await api.health(controller.signal) }
  catch { if (!controller.signal.aborted) ready.value = null }
  finally { if (healthController === controller) healthLoading.value = false }
}

function search() {
  applied.value = { q: q.value.trim(), workshop: workshop.value.trim() }
  void load([null])
}

function clearFilters() { q.value = ''; workshop.value = ''; search() }
function nextPage() {
  if (page.value.next_cursor != null) void load([...cursors.value, page.value.next_cursor])
}
function previousPage() { if (pageNumber.value > 1) void load(cursors.value.slice(0, -1)) }

function openCreate() {
  detailController?.abort()
  selected.value = null
  dialogError.value = ''
  mode.value = 'create'
}

async function openDevice(device: Device, target: 'detail' | 'edit') {
  detailController?.abort()
  const controller = new AbortController()
  detailController = controller
  dialogError.value = ''
  try {
    const detail = await api.get(device.id, controller.signal)
    if (controller.signal.aborted) return
    selected.value = detail
    mode.value = target
  } catch (error) { if (!controller.signal.aborted) notify(errorText(error)) }
}

function confirmDelete(device: Device) {
  detailController?.abort()
  selected.value = device
  dialogError.value = ''
  mode.value = 'delete'
}

function closeDialog() { if (!busy.value) { mode.value = null; dialogError.value = '' } }

async function save(payload: DeviceInput) {
  if (busy.value) return
  dialogError.value = ''
  busy.value = true
  try {
    if (mode.value === 'create') {
      await api.enroll(payload.code)
      notify('设备已接入')
    } else if (mode.value === 'edit' && selected.value) {
      const { name, workshop, status } = payload
      await api.update(selected.value.id, { name, workshop, status })
      notify('设备已更新')
    }
    mode.value = null
    await load(cursors.value, true)
  } catch (error) { dialogError.value = errorText(error) }
  finally { busy.value = false }
}

async function remove() {
  if (!selected.value || busy.value) return
  dialogError.value = ''
  busy.value = true
  try {
    await api.remove(selected.value.id)
    mode.value = null
    notify('设备已删除')
    await load(cursors.value, true)
  } catch (error) { dialogError.value = errorText(error) }
  finally { busy.value = false }
}

async function openToken() {
  tokenDraft.value = session.token
  await nextTick()
  tokenDialog.value?.showModal()
}

function saveToken() {
  session.setToken(tokenDraft.value)
  tokenDialog.value?.close()
  notify('访问设置已保存')
  void load([null])
}

function formatDate(value: string) {
  return new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date(value))
}

function syncPage() {
  modelPage.value = window.location.hash === '#models'
  chatPage.value = window.location.hash === '#chat'
  if (!modelPage.value && !chatPage.value) void load()
}
onMounted(() => { void load(); void refreshHealth(); window.addEventListener('hashchange', syncPage); liveTimer = setInterval(refreshLivePage, 2000) })
onBeforeUnmount(() => {
  window.removeEventListener('hashchange', syncPage)
  clearInterval(liveTimer); liveController?.abort(); listController?.abort(); healthController?.abort(); detailController?.abort(); clearTimeout(toastTimer)
})
</script>

<template>
  <div class="shell">
    <aside class="sidebar" aria-label="主导航">
      <a class="brand" href="/" aria-label="ZhivAI 智维主页"><div class="brand-symbol"><Activity :size="27" :stroke-width="2.5" /></div><div><strong>Zhiv<span>AI</span></strong><small>智能设备运维</small></div></a>
      <div class="navigation">
        <span class="nav-heading">工作台</span>
        <a href="#devices" class="nav-item" :class="{ active: !modelPage && !chatPage }" :aria-current="!modelPage && !chatPage ? 'page' : undefined"><HardDrive :size="19" /><span>设备管理</span></a>
        <a href="#chat" class="nav-item" :class="{ active: chatPage }" :aria-current="chatPage ? 'page' : undefined"><MessageSquare :size="19" /><span>运维问答</span></a>
        <a href="#models" class="nav-item" :class="{ active: modelPage }" :aria-current="modelPage ? 'page' : undefined"><Cpu :size="19" /><span>模型配置</span></a>
        <a href="http://127.0.0.1:8001/" target="_blank" rel="noopener" class="nav-item"><Activity :size="19" /><span>设备控制室</span><ArrowUpRight class="nav-arrow" :size="14" /></a>
        <a href="/docs" target="_blank" rel="noopener" class="nav-item"><BookOpen :size="19" /><span>API 文档</span> <ArrowUpRight class="nav-arrow" :size="14" /></a>
      </div>
      <div class="sidebar-bottom">
        <div class="service-panel">
          <div class="service-heading"><span :class="['health-dot', healthClass]"></span><strong>{{ healthLabel }}</strong><button class="sidebar-icon" title="刷新服务状态" aria-label="刷新服务状态" @click="refreshHealth"><RefreshCw :size="15" :class="{ spin: healthLoading }" /></button></div>
          <div v-for="check in ready?.checks || []" :key="check.name" class="service-check" :title="check.name === 'redis' ? 'Redis 提供设备缓存和接口限流，本地演示可不启用。' : '业务数据持久化存储'"><span>{{ check.name }}</span><span>{{ check.status === 'ok' ? '正常' : check.status === 'not_configured' ? '未配置' : '不可用' }}</span></div>
        </div>
      </div>
    </aside>

    <main class="workspace">
      <header class="topbar"><div class="breadcrumb"><Layers3 :size="18" /><span>运维工作台</span><span class="crumb-divider">/</span><strong>{{ modelPage ? '模型配置' : chatPage ? '运维问答' : '设备管理' }}</strong></div><button v-if="ready?.auth_required || session.token" class="button access-button" title="配置访问 ZhivAI 后端的读写权限令牌" @click="openToken"><KeyRound :size="15" />{{ session.token ? '令牌已设置' : '访问设置' }}</button></header>
      <div class="main-content" :class="{ 'chat-workspace': chatPage }">
        <ModelSettings v-if="modelPage" />
        <ChatPage v-else-if="chatPage" />
        <template v-else>
        <section class="page-heading device-heading"><h1>设备管理</h1><button class="button button-primary add-button" @click="openCreate"><Plus :size="18" />新增设备</button></section>

        <section v-if="!listError" class="summary" aria-label="当前页设备状态">
          <article class="summary-item total">
            <div class="metric-heading"><span class="metric-label">本页设备</span><div class="metric-icon"><Database :size="19" /></div></div>
            <strong>{{ loading ? '–' : items.length }}</strong>
            <div class="metric-track" aria-hidden="true"><span class="track-online" :style="{ flex: counts.online }"></span><span class="track-offline" :style="{ flex: counts.offline }"></span><span class="track-unknown" :style="{ flex: counts.unknown }"></span></div>
          </article>
          <article class="summary-item metric-online">
            <div class="metric-heading"><span class="metric-label">在线</span><div class="metric-icon"><Wifi :size="19" /></div></div>
            <strong>{{ loading ? '–' : counts.online }}</strong>
            <div class="metric-track" aria-hidden="true"><span class="track-online" :style="{ width: `${items.length ? counts.online / items.length * 100 : 0}%` }"></span></div>
          </article>
          <article class="summary-item metric-offline">
            <div class="metric-heading"><span class="metric-label">离线</span><div class="metric-icon"><WifiOff :size="19" /></div></div>
            <strong>{{ loading ? '–' : counts.offline }}</strong>
            <div class="metric-track" aria-hidden="true"><span class="track-offline" :style="{ width: `${items.length ? counts.offline / items.length * 100 : 0}%` }"></span></div>
          </article>
          <article class="summary-item metric-unknown">
            <div class="metric-heading"><span class="metric-label">状态未知</span><div class="metric-icon"><CircleHelp :size="19" /></div></div>
            <strong>{{ loading ? '–' : counts.unknown }}</strong>
            <div class="metric-track" aria-hidden="true"><span class="track-unknown" :style="{ width: `${items.length ? counts.unknown / items.length * 100 : 0}%` }"></span></div>
          </article>
        </section>

        <section class="registry" aria-labelledby="registry-heading">
          <div class="registry-header"><div><h2 id="registry-heading">设备台账</h2></div><button class="button button-secondary refresh-button" :disabled="loading" @click="load()"><RefreshCw :size="16" :class="{ spin: loading }" />刷新</button></div>
          <form class="filters" @submit.prevent="search">
            <label class="search-field"><Search :size="17" /><input v-model="q" maxlength="32" aria-label="设备编号或名称" placeholder="设备编号或名称" /></label>
            <label class="search-field workshop-field"><input v-model="workshop" maxlength="32" aria-label="所属车间" placeholder="所属车间（精确匹配）" /></label>
            <button class="button button-filter" type="submit">搜索</button><button class="button button-plain" type="button" @click="clearFilters">重置</button>
          </form>

          <div class="table-wrap" :aria-busy="loading">
            <table class="device-table">
              <thead><tr><th>设备编号 / 名称</th><th>所属车间</th><th>状态</th><th>最后更新</th><th>操作</th></tr></thead>
              <tbody>
                <tr v-for="device in loading ? [] : items" :key="device.id">
                  <td data-label="设备"><button class="device-link" @click="openDevice(device, 'detail')"><span class="equipment-icon"><HardDrive :size="19" /></span><span><strong>{{ device.name }}</strong><code>{{ device.code }} · {{ sourceNames[device.source] }}</code></span></button></td>
                  <td data-label="所属车间">{{ device.workshop }}</td>
                  <td data-label="状态"><span :class="['status', `status-${device.status}`]"><i></i>{{ statusNames[device.status] }}</span></td>
                  <td data-label="最后更新" class="date-cell">{{ formatDate(device.updated_at) }}</td>
                  <td data-label="操作"><div class="row-actions"><button class="text-button" @click="openDevice(device, 'detail')">详情</button><button v-if="device.source !== 'external'" class="text-button" @click="openDevice(device, 'edit')">编辑</button><button class="text-button danger-text" @click="confirmDelete(device)" :aria-label="device.source === 'external' ? '解除接入' : '删除设备'" :title="device.source === 'external' ? `解除接入 ${device.name}` : `删除 ${device.name}`"><Trash2 :size="16" /></button></div></td>
                </tr>
              </tbody>
            </table>
            <div v-if="loading" class="table-skeleton" role="status" aria-label="正在读取设备"><div v-for="row in 5" :key="row" class="skeleton-row"><span class="skeleton-block skeleton-device"></span><span class="skeleton-block"></span><span class="skeleton-block skeleton-status"></span><span class="skeleton-block"></span></div></div>
            <div v-else-if="listError" class="table-state table-error" role="alert"><CircleAlert :size="32" /><h3>设备列表加载失败</h3><p>{{ listError }}</p><button class="button button-secondary" @click="load()">重新加载</button></div>
            <div v-else-if="!items.length" class="table-state"><div class="empty-icon"><HardDrive :size="32" /></div><h3>{{ filtered ? '未找到匹配设备' : '设备台账为空' }}</h3><p>{{ filtered ? '调整检索条件再试一次。' : '新增第一台设备，开始管理现场资产。' }}</p><button v-if="filtered" class="button button-secondary" @click="clearFilters">清除筛选</button><button v-else class="button button-primary" @click="openCreate"><Plus :size="16" />新增设备</button></div>
          </div>
          <footer class="table-footer"><span>共 {{ loading || listError ? '—' : page.total }} 条记录，共 {{ loading || listError ? '—' : totalPages }} 页 · 本页 {{ loading || listError ? '—' : items.length }} 条</span><div class="pagination"><label>每页 <select v-model.number="limit" :disabled="loading" @change="load([null])"><option :value="10">10 条</option><option :value="20">20 条</option><option :value="50">50 条</option></select></label><button class="icon-button page-button" aria-label="上一页" :disabled="loading || pageNumber === 1" @click="previousPage"><ChevronLeft :size="19" /></button><span class="page-current">{{ loading || listError ? '—' : page.total ? pageNumber : 0 }}</span><button class="icon-button page-button" aria-label="下一页" :disabled="loading || !page.has_more" @click="nextPage"><ChevronRight :size="19" /></button></div></footer>
        </section>
        </template>
      </div>
    </main>

    <DeviceDialog :mode="mode" :device="selected" :busy="busy" :error="dialogError" @close="closeDialog" @save="save" @remove="remove" @edit="mode = 'edit'" />
    <dialog ref="tokenDialog" class="dialog" aria-labelledby="token-title"><div class="dialog-body"><header class="dialog-header"><h2 id="token-title">访问设置</h2><button class="icon-button" aria-label="关闭访问设置" @click="tokenDialog?.close()"><X :size="20" /></button></header><form @submit.prevent="saveToken"><label class="field"><span>ZhivAI API 访问令牌</span><input v-model="tokenDraft" type="password" autocomplete="off" placeholder="输入服务端配置的读或写令牌"/><small>控制设备查询、编辑及模型设置等系统权限。令牌与百炼 API Key 分开配置，本地未启用鉴权时可留空。</small></label><footer class="dialog-footer"><button class="button button-secondary" type="button" @click="tokenDialog?.close()">取消</button><button class="button button-primary" type="submit">保存设置</button></footer></form></div></dialog>
    <div v-if="toast" class="toast" role="status"><CheckCircle2 :size="19" /><span>{{ toast }}</span><button class="icon-button" aria-label="关闭提示" @click="toast = ''"><X :size="16" /></button></div>
  </div>
</template>
