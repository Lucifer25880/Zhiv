<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { X, LoaderCircle, Trash2 } from '@lucide/vue'
import { statusNames } from './types'
import type { Device, DeviceInput } from './types'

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
const form = ref<DeviceInput>({ code: '', name: '', workshop: '', status: 'offline' })
const titles = { create: '新增设备', edit: '编辑设备', detail: '设备详情', delete: '删除设备' } as const
const title = computed(() => props.mode ? titles[props.mode] : '')

watch(() => props.mode, async mode => {
  if (!mode) {
    dialog.value?.close()
    return
  }
  if (mode === 'create') form.value = { code: '', name: '', workshop: '', status: 'offline' }
  if (mode === 'edit' && props.device) {
    const { code, name, workshop, status } = props.device
    form.value = { code, name, workshop, status }
  }
  await nextTick()
  if (dialog.value && !dialog.value.open && props.mode) dialog.value.showModal()
})

function cancel(event: Event) {
  event.preventDefault()
  if (!props.busy) emit('close')
}

function submit() {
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

      <form v-if="mode === 'create' || mode === 'edit'" @submit.prevent="submit">
        <div class="form-grid">
          <label class="field">
            <span>设备编号 <span class="required">*</span></span>
            <input v-model="form.code" required pattern="ZH-[A-Z]-[0-9]{6}" maxlength="11" :disabled="mode === 'edit' || busy" placeholder="ZH-A-000001" />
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
            <select v-model="form.status" :disabled="busy">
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
          <dt>运行状态</dt><dd><span :class="['status', `status-${device.status}`]"><i></i>{{ statusNames[device.status] }}</span></dd>
          <dt>创建时间</dt><dd>{{ dateLabel(device.created_at) }}</dd>
          <dt>更新时间</dt><dd>{{ dateLabel(device.updated_at) }}</dd>
        </dl>
        <footer class="dialog-footer"><button class="button button-secondary" @click="emit('close')">返回列表</button><button class="button button-primary" @click="emit('edit')">编辑设备</button></footer>
      </template>

      <template v-else-if="mode === 'delete' && device">
        <div class="delete-warning"><Trash2 :size="25" /><div><strong>{{ device.name }}</strong><p>{{ device.code }} 将从设备台账中移除，设备记录会在数据库中保留。</p></div></div>
        <footer class="dialog-footer">
          <button class="button button-secondary" :disabled="busy" @click="emit('close')">取消</button>
          <button class="button button-danger" :disabled="busy" @click="emit('remove')"><LoaderCircle v-if="busy" :size="16" class="spin" />确认删除</button>
        </footer>
      </template>
    </div>
  </dialog>
</template>
