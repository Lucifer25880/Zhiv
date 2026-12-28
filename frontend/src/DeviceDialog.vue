<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { X, LoaderCircle, Trash2 } from '@lucide/vue'
import { statusNames, sourceNames } from './types'
import { ApiError, createApi } from './api'
import { useSession } from './session'
import type { Device, DeviceDiagnosis, DeviceInput, DeviceTelemetry } from './types'

const props = defineProps<{
  mode: 'create' | 'edit' | 'detail' | 'delete' | null
  device: Device | null
  busy: boolean
  error: string
}>()
const emit = defineEmits<{
  close: []
  save: [payload: DeviceInput]
  remove: []
  edit: []
}>()

const dialog = ref<HTMLDialogElement | null>(null)
const api = createApi(() => useSession().token)
const telemetry = ref<DeviceTelemetry | null>(null)
const telemetryError = ref('')
const observation = ref('')
const diagnosis = ref<DeviceDiagnosis | null>(null)
const diagnosisLoading = ref(false)
const diagnosisError = ref('')
const severityNames = { low: '低', medium: '中', high: '高', unknown: '待复核' }
let diagnosisController: AbortController | undefined

async function runDiagnosis(id: number) {
  const controller = new AbortController()
  diagnosisController = controller
  diagnosisLoading.value = true
  diagnosisError.value = ''
  diagnosis.value = null
  try {
    diagnosis.value = await api.diagnose(id, observation.value.trim(), controller.signal)
  } catch (error) {
    if (!controller.signal.aborted) {
      diagnosisError.value = error instanceof ApiError ? error.message : '诊断请求失败'
    }
  } finally {
    if (diagnosisController === controller) diagnosisLoading.value = false
  }
}
const selectedMetric = ref('')
const metricNames = computed(() => [...new Set(telemetry.value?.points.flatMap(point => Object.keys(point.metrics)) ?? [])])
const metricPoints = computed(() => telemetry.value?.points.flatMap(point => {
  const metric = point.metrics[selectedMetric.value]
  return metric ? [{ ...metric, time: point.observed_at ?? `相对时间 ${point.elapsed_hour} 小时` }] : []
}) ?? [])
watch(metricNames, names => { if (!names.includes(selectedMetric.value)) selectedMetric.value = names[0] || '' })
let telemetryController: AbortController | undefined
let telemetryTimer: ReturnType<typeof setInterval> | undefined
const currentStatus = computed(() => telemetry.value?.status ?? props.device?.status ?? 'unknown')
async function loadTelemetry(id: number, quiet = false) {
  if (quiet && telemetryController) return
  telemetryController?.abort()
  const controller = new AbortController()
  telemetryController = controller
  if (!quiet) telemetry.value = null
  telemetryError.value = ''
  try { const result = await api.telemetry(id, controller.signal); if (!controller.signal.aborted) telemetry.value = result }
  catch { if (!controller.signal.aborted) telemetryError.value = '监测数据加载失败' }
  finally { if (telemetryController === controller) telemetryController = undefined }
}
const form = ref<DeviceInput>({ code: '', name: '', workshop: '', status: 'unknown' })
const candidates = ref<DeviceInput[]>([])
const discoveryLoading = ref(false)
const discoveryError = ref('')
let discoveryController: AbortController | undefined
const candidate = computed(() => candidates.value.find(item => item.code === form.value.code))

async function discover() {
  discoveryController?.abort()
  const controller = new AbortController()
  discoveryController = controller
  discoveryLoading.value = true
  discoveryError.value = ''
  candidates.value = []
  form.value.code = ''
  try { candidates.value = await api.discover(controller.signal) }
  catch (error) { if (!controller.signal.aborted) discoveryError.value = error instanceof ApiError ? error.message : '设备发现失败' }
  finally { if (discoveryController === controller) discoveryLoading.value = false }
}
const titles = { create: '新增设备', edit: '编辑设备', detail: '设备详情', delete: '删除设备' } as const
const title = computed(() => props.mode === 'delete' && props.device?.source === 'external' ? '解除设备接入' : props.mode ? titles[props.mode] : '')

watch(() => props.mode, async mode => {
  discoveryController?.abort()
  diagnosisController?.abort()
  diagnosisLoading.value = false
  diagnosis.value = null
  diagnosisError.value = ''
  observation.value = ''
  clearInterval(telemetryTimer)
  telemetryController?.abort()
  telemetryController = undefined
  if (mode === 'detail' && props.device) {
    void loadTelemetry(props.device.id)
    if (props.device.source === 'external' || props.device.source === 'simulated') telemetryTimer = setInterval(() => { if (props.device && !document.hidden) void loadTelemetry(props.device.id, true) }, 2000)
  }
  if (!mode) {
    dialog.value?.close()
    return
  }
  if (mode === 'create') {
    form.value = { code: '', name: '', workshop: '', status: 'unknown' }
    void discover()
  }
  if (mode === 'edit' && props.device) {
    const { code, name, workshop, status } = props.device
    form.value = { code, name, workshop, status }
  }
  await nextTick()
  if (dialog.value && !dialog.value.open && props.mode) dialog.value.showModal()
})

onBeforeUnmount(() => { clearInterval(telemetryTimer); telemetryController?.abort(); diagnosisController?.abort(); discoveryController?.abort() })

function cancel(event: Event) {
  event.preventDefault()
  if (!props.busy) emit('close')
}

function submit() {
  if (props.mode === 'create') {
    if (candidate.value) emit('save', candidate.value)
    return
  }
  emit('save', {
    ...form.value,
    code: form.value.code.trim(),
    name: form.value.name.trim(),
    workshop: form.value.workshop.trim(),
  })
}

function dateLabel(value: string) {
  return new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'medium' }).format(new Date(value))
}
</script>

<template>
  <dialog ref="dialog" class="dialog" aria-labelledby="device-dialog-title" @cancel="cancel">
    <div v-if="mode" class="dialog-body">
      <header class="dialog-header">
        <h2 id="device-dialog-title">{{ title }}</h2>
        <button class="icon-button" type="button" :disabled="busy" aria-label="关闭" @click="emit('close')"><X :size="20" /></button>
      </header>
      <div v-if="error" class="notice notice-error" role="alert">{{ error }}</div>

      <form v-if="mode === 'create'" @submit.prevent="submit">
        <div class="form-grid">
          <label class="field"><span>接入方式</span><input value="工业设备网关 · HTTP API" disabled /></label>
          <label class="field"><span>待接入设备</span><select v-model="form.code" required :disabled="busy || discoveryLoading || !candidates.length"><option value="">{{ discoveryLoading ? '正在发现设备…' : '请选择设备' }}</option><option v-for="item in candidates" :key="item.code" :value="item.code">{{ item.name }} · {{ item.code }}</option></select></label>
          <button class="button button-secondary" type="button" :disabled="busy || discoveryLoading" @click="discover">刷新设备列表</button>
          <p v-if="discoveryError" class="result-bad" role="alert">{{ discoveryError }}</p>
          <p v-else-if="!discoveryLoading && !candidates.length">暂无待接入设备，请先在设备网关配置设备，再刷新列表。</p>
          <dl v-if="candidate" class="detail-grid"><dt>设备编号</dt><dd>{{ candidate.code }}</dd><dt>设备名称</dt><dd>{{ candidate.name }}</dd><dt>所属车间</dt><dd>{{ candidate.workshop }}</dd><dt>当前状态</dt><dd>{{ statusNames[candidate.status] }}</dd></dl>
        </div>
        <footer class="dialog-footer"><button type="button" class="button button-secondary" :disabled="busy" @click="emit('close')">取消</button><button class="button button-primary" :disabled="busy || !candidate || discoveryLoading" type="submit"><LoaderCircle v-if="busy" :size="16" class="spin" />{{ busy ? '接入中' : '确认接入' }}</button></footer>
      </form>

      <form v-else-if="mode === 'edit'" @submit.prevent="submit">
        <div class="form-grid">
          <label class="field">
            <span>设备编号 <span class="required">*</span></span>
            <input v-model="form.code" required pattern="ZH-[A-Z]-[0-9]{6}" maxlength="11" disabled placeholder="ZH-A-000001" />
            <small>编号格式 ZH-A-000001，创建后固定。</small>
          </label>
          <label class="field">
            <span>设备名称 <span class="required">*</span></span>
            <input v-model="form.name" required maxlength="64" :disabled="busy" placeholder="例如 一号循环泵" />
          </label>
          <label class="field">
            <span>所属车间 <span class="required">*</span></span>
            <input v-model="form.workshop" required maxlength="32" :disabled="busy" placeholder="例如 泵站 A" />
          </label>
          <label class="field">
            <span>运行状态 <span class="required">*</span></span>
            <select v-model="form.status" :disabled="busy || device?.source === 'metropt' || device?.source === 'uconn'">
              <option v-for="(label, value) in statusNames" :key="value" :value="value">{{ label }}</option>
            </select>
          </label>
        </div>
        <footer class="dialog-footer">
          <button type="button" class="button button-secondary" :disabled="busy" @click="emit('close')">取消</button>
          <button class="button button-primary" :disabled="busy" type="submit"><LoaderCircle v-if="busy" :size="16" class="spin" />{{ busy ? '保存中' : '保存设备' }}</button>
        </footer>
      </form>

      <template v-else-if="mode === 'detail' && device">
        <div class="detail-hero"><strong>{{ device.name }}</strong><code>{{ device.code }}</code></div>
        <dl class="detail-grid">
          <dt>所属车间</dt><dd>{{ device.workshop }}</dd>
          <dt>数据来源</dt><dd><a v-if="device.source_ref" :href="device.source_ref" target="_blank" rel="noopener noreferrer">{{ sourceNames[device.source] }} ↗</a><span v-else>{{ sourceNames[device.source] }}</span></dd>
          <dt>运行状态</dt><dd><span :class="['status', `status-${device.status}`]"><i></i>{{ statusNames[device.status] }}</span></dd>
          <dt>创建时间</dt><dd>{{ dateLabel(device.created_at) }}</dd>
          <dt>更新时间</dt><dd>{{ dateLabel(device.updated_at) }}</dd>
        </dl>
        <section class="telemetry-panel">
          <div class="telemetry-heading"><h3>设备监测</h3><button class="button button-secondary" @click="loadTelemetry(device.id)">刷新</button></div>
          <p v-if="telemetryError" class="result-bad">{{ telemetryError }}</p>
          <template v-else-if="telemetry">
            <p>{{ telemetry.note }}</p>
            <template v-if="telemetry.points.length">
              <p>{{ telemetry.points.at(-1)?.observed_at ?? `相对时间 ${telemetry.points.at(-1)?.elapsed_hour} 小时` }} · {{ telemetry.points.at(-1)?.samples }} 个采样</p>
              <label class="field"><span>监测指标</span><select v-model="selectedMetric"><option v-for="name in metricNames" :key="name" :value="name">{{ name }}</option></select></label>
              <div v-if="metricPoints.length" class="telemetry-metrics"><div><small>平均值</small><strong>{{ metricPoints.at(-1)?.mean.toFixed(3) }}</strong></div><div><small>采样范围</small><strong>{{ metricPoints.at(-1)?.min.toFixed(3) }} – {{ metricPoints.at(-1)?.max.toFixed(3) }}</strong></div></div>
              <details v-if="metricPoints.length > 1" class="telemetry-history"><summary>查看最近 {{ metricPoints.length }} 条记录</summary><div v-for="point in metricPoints.slice().reverse()" :key="point.time"><span>{{ point.time }}</span><strong>{{ point.mean.toFixed(3) }}</strong></div></details>
            </template>
          </template><p v-else>正在读取监测数据…</p>
        </section>
        <details class="telemetry-history">
          <summary>诊断与工单草稿</summary>
          <label class="field"><span>现场观察（可选）</span><input v-model="observation" maxlength="1000" :disabled="diagnosisLoading" placeholder="例如振动增大或出现异响"/></label>
          <button class="button button-secondary diagnosis-button" :disabled="diagnosisLoading" @click="runDiagnosis(device.id)">{{ diagnosisLoading ? '诊断中…' : '生成诊断' }}</button>
          <p v-if="diagnosisError" class="result-bad" role="alert">{{ diagnosisError }} <a href="#models" @click="emit('close')">模型配置</a></p>
          <section v-if="diagnosis" class="diagnosis-result" aria-live="polite">
            <strong>风险等级 · {{ severityNames[diagnosis.report.severity] }}</strong>
            <p>{{ diagnosis.report.probable_cause || '现有资料不足以确认故障原因。' }}</p>
            <p>{{ diagnosis.report.next_action }}</p>
            <ul v-if="diagnosis.report.evidence_ids.length">
              <li v-for="id in diagnosis.report.evidence_ids" :key="id">
                {{ id }} · {{ diagnosis.evidence[id]?.observed_at ?? `相对时间 ${diagnosis.evidence[id]?.elapsed_hour} 小时` }}
              </li>
            </ul>
            <strong>工单草稿 · {{ diagnosis.work_order.title }}</strong>
            <p>{{ diagnosis.work_order.description }}</p>
          </section>
        </details>
        <footer class="dialog-footer"><button class="button button-secondary" @click="emit('close')">返回列表</button><button v-if="device.source !== 'external'" class="button button-primary" @click="emit('edit')">编辑设备</button></footer>
      </template>

      <template v-else-if="mode === 'delete' && device">
        <div class="delete-warning"><Trash2 :size="25" /><div><strong>{{ device.name }}</strong><p>{{ device.code }} {{ device.source === 'external' ? '将从平台解除接入，可通过设备网关重新注册。' : '将从设备台账中移除，设备记录会在数据库中保留。' }}</p></div></div>
        <footer class="dialog-footer">
          <button class="button button-secondary" :disabled="busy" @click="emit('close')">取消</button>
          <button class="button button-danger" :disabled="busy" @click="emit('remove')"><LoaderCircle v-if="busy" :size="16" class="spin" />确认删除</button>
        </footer>
      </template>
    </div>
  </dialog>
</template>
