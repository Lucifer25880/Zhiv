<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ArrowUp, ArrowUpRight, Activity, Bot, CheckCircle2, CircleAlert, Cpu, LoaderCircle, MessageSquare, Plus, Wrench, Search, BookOpen, MapPin, Trash2, Square } from '@lucide/vue'
import { createApi } from './api'
import { useChatHistory } from './chatHistory'
import { useSession } from './session'
import type { ChatResult, ModelSettings, ToolApproval } from './types'

const session = useSession()
const api = createApi(() => session.token)
const settings = ref<ModelSettings | null>(null)
const chat = useChatHistory()
const transcript = ref<HTMLElement | null>(null)
const deleteDialog = ref<HTMLDialogElement | null>(null)
const deleteTarget = ref<{ id: string; title: string } | null>(null)
const deleting = ref(false)
const deciding = ref<string | null>(null)
const approvalError = ref('')
const approvalStatus: Record<string, string> = { pending: '待确认', executing: '执行中', succeeded: '已执行', failed: '执行失败', rejected: '已取消', unknown: '结果待核实' }

function approvalAction(approval: ToolApproval) {
  return approval.tool_name === 'configure_gateway_device' ? '调整设备参数' : approval.arguments.action === 'start' ? '启动设备' : '停止设备'
}
async function decide(call: ChatResult['tool_calls'][number], decision: 'approve' | 'reject') {
  if (!call.approval || deciding.value) return
  deciding.value = call.approval.id; approvalError.value = ''
  try {
    call.approval = await api.decideApproval(call.approval.id, decision)
    call.ok = call.approval.status === 'succeeded'
    call.error = call.ok ? null : call.approval.status
    void chat.refresh()
  } catch (error) { approvalError.value = error instanceof Error ? error.message : '操作确认失败' }
  finally { deciding.value = null }
}

function askDelete(item: { id: string; title: string }) {
  deleteTarget.value = item
  deleteDialog.value?.showModal()
}

async function confirmDelete() {
  if (!deleteTarget.value || deleting.value) return
  deleting.value = true
  try {
    await chat.deleteConversation(deleteTarget.value.id)
    deleteDialog.value?.close()
  } finally { deleting.value = false }
}

let poll: ReturnType<typeof setInterval> | undefined
const examples = [
  { icon: Search, title: '查询设备运行状态', prompt: '当前设备有多少台正在运行？' },
  { icon: BookOpen, title: '故障诊断资料', prompt: '设备故障诊断需要哪些现场资料？' },
  { icon: MapPin, title: '设备控制能力', prompt: '当前接入的设备支持哪些控制指令？' },
]

onMounted(async () => {
  void chat.refresh()
  poll = setInterval(() => { if (chat.history.some(chat.isPending)) void chat.refresh() }, 3000)
  try { settings.value = await api.modelSettings() }
  catch { settings.value = null }
  void scrollToEnd()
})
onBeforeUnmount(() => { if (poll) clearInterval(poll) })

async function scrollToEnd() {
  await nextTick()
  if (transcript.value) transcript.value.scrollTop = transcript.value.scrollHeight
}

function send() {
  void chat.send()
}

watch(() => [chat.activeId, chat.active?.turns.length, chat.busy, chat.active?.turns.at(-1)?.result?.answer, chat.active?.turns.at(-1)?.result?.tool_calls.length], () => { void scrollToEnd() })

function formatTime(value: number) {
  return new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }).format(new Date(value))
}
</script>

<template>
  <section class="chat-page">
    <div class="chat-layout">
      <aside class="registry chat-history" aria-label="问答历史">
        <div class="chat-history-header"><button class="button button-primary new-chat-button" :disabled="chat.loading" @click="chat.newConversation()"><Plus :size="18"/>新问答</button><h2>问答历史</h2></div>
        <div v-if="chat.historyError" class="model-feedback model-error" role="alert">{{ chat.historyError }}<button class="text-button" @click="chat.refresh(true)">重试</button></div>
        <div class="chat-history-list">
          <div v-for="item in chat.history" :key="item.id" class="chat-history-row" :class="{ 'chat-history-active': item.id === chat.activeId }">
          <button type="button" class="chat-history-item" :aria-current="item.id === chat.activeId ? 'true' : undefined" @click="chat.select(item.id)">
            <MessageSquare :size="15"/><span><strong>{{ item.title }}</strong><small>{{ chat.isPending(item) ? '正在回答…' : formatTime(item.updatedAt) }}</small></span>
            <LoaderCircle v-if="chat.isPending(item)" :size="15" class="spin"/>
          </button>
          <button type="button" class="icon-button chat-delete" :aria-label="`删除会话 ${item.title}`"
            title="删除会话" :disabled="chat.loading || chat.isPending(item)" @click="askDelete(item)"><Trash2 :size="15"/></button>
          </div>
        </div>
      </aside>
      <div class="registry chat-panel">
      <header class="chat-header">
        <div class="model-provider-icon assistant-icon"><Activity :size="23"/></div>
        <h1>运维问答</h1>
        <a class="chat-model-link" href="#models"><Cpu :size="16"/>{{ settings?.key_configured ? settings.chat_model : '配置模型' }}</a>
      </header>
      <div ref="transcript" class="chat-transcript" aria-live="polite">
        <div v-if="!chat.active?.turns.length" class="chat-empty">
          <div class="chat-empty-icon"><Activity :size="36" :stroke-width="2"/></div>
          <h2>今天想了解什么？</h2>
          <p>向 ZhivAI 提问，从设备数据中获取答案。</p>
          <div class="chat-examples"><button v-for="example in examples" :key="example.title" class="chat-example" :disabled="!chat.active" @click="chat.draft = example.prompt"><component :is="example.icon" :size="19"/><span><strong>{{ example.title }}</strong><small>{{ example.prompt }}</small></span><ArrowUpRight :size="16" class="example-arrow"/></button></div>
        </div>
        <article v-for="(turn, index) in chat.active?.turns || []" :key="index" class="chat-turn">
          <div class="chat-question">{{ turn.question }}</div>
          <div class="chat-answer">
            <div class="chat-avatar"><Bot :size="19"/></div>
            <div class="chat-answer-body">
              <strong>ZhivAI</strong>
              <div v-if="turn.result?.answer || turn.status === 'completed'" class="chat-answer-text">{{ turn.result?.answer || '模型未返回文本。' }}</div>
              <div v-if="turn.status === 'failed'" class="model-feedback model-error" role="alert"><CircleAlert :size="17"/>{{ turn.error || '此前的回答未完成，请重新发送。' }}</div>
              <div v-else-if="turn.status === 'cancelled'" class="chat-limit">已停止生成</div>
              <div v-else-if="turn.status === 'pending'" class="chat-pending"><LoaderCircle class="spin" :size="17"/>{{ chat.progress }}</div>
              <div v-if="turn.result?.tool_calls.length" class="chat-tools">
                <div class="chat-tools-heading"><Wrench :size="15"/>工具执行记录</div>
                <div v-for="call in turn.result.tool_calls" :key="call.call_id" class="chat-tool-row">
                  <CheckCircle2 v-if="call.ok" :size="16" class="result-ok"/><CircleAlert v-else :size="16" class="result-bad"/>
                  <span>{{ call.tool_name }}<small v-if="call.device_code"> · {{ call.device_code }}</small><small v-if="call.error"> · {{ call.error }}</small></span><small>{{ call.elapsed_ms.toFixed(0) }} ms</small>
                </div>
                <div v-for="call in turn.result.tool_calls.filter(item => item.approval)" :key="`approval-${call.call_id}`" class="approval-card">
                  <template v-if="call.approval">
                    <strong>{{ approvalAction(call.approval) }} · {{ approvalStatus[call.approval.status] || call.approval.status }}</strong>
                    <p>设备编号 {{ call.approval.arguments.device_code }}</p>
                    <p v-if="call.approval.tool_name === 'configure_gateway_device'">目标值 {{ call.approval.arguments.target }} · 负载 {{ call.approval.arguments.load_pct }}%</p>
                    <small v-if="call.approval.status === 'pending'">请核对设备及参数后确认。确认有效期 5 分钟。</small>
                    <p v-if="call.approval.result && call.approval.status === 'failed'">{{ call.approval.result.message || '设备接口拒绝操作，请查询当前状态。' }}</p>
                    <div v-if="call.approval.status === 'pending' && turn.status === 'completed'" class="approval-actions"><button type="button" class="button button-secondary" :disabled="Boolean(deciding)" @click="decide(call,'reject')">取消操作</button><button type="button" class="button button-primary" :disabled="Boolean(deciding)" @click="decide(call,'approve')">确认执行</button></div>
                  </template>
                </div>
                <p v-if="approvalError" class="result-bad" role="alert">{{ approvalError }}</p>
              </div>
              <small v-if="turn.result?.step_limit_reached" class="chat-limit">本次查询已用完工具调用轮次，回答基于已查到的资料。</small>
              <small v-if="turn.result?.metrics" class="chat-limit">{{ turn.result.metrics.cache_hit ? '缓存命中' : turn.result.metrics.models.join('、') }}<span v-if="turn.result.metrics.route === 'fallback_primary'"> · 已回退主模型</span> · {{ turn.result.metrics.input_tokens + turn.result.metrics.output_tokens }} Token · {{ turn.result.metrics.elapsed_ms }} ms<span v-if="turn.result.metrics.ttft_ms != null"> · 首文本 {{ turn.result.metrics.ttft_ms }} ms</span><span v-if="turn.result.metrics.cost_usd !== null"> · ${{ Number(turn.result.metrics.cost_usd).toFixed(6) }}</span><span v-if="turn.result.metrics.unknown_usage_calls"> · 部分用量未知</span></small>
              <small v-if="turn.source === 'browser_import'" class="chat-limit">已从旧版浏览器历史导入</small>
            </div>
          </div>
        </article>
      </div>
      <form class="chat-composer" @submit.prevent="send"><div class="composer-box">
        <textarea v-model="chat.draft" aria-label="输入运维问题" placeholder="输入设备编号或运维问题..." rows="2" maxlength="2000" :disabled="chat.busy || !chat.active" @keydown.enter.exact.prevent="send"/>
        <div class="composer-footer"><span>Enter 发送 · Shift + Enter 换行</span><button v-if="chat.busy" type="button" class="button button-primary send-button" aria-label="停止生成" title="停止生成" :disabled="!chat.canStop" @click="chat.stop"><Square :size="16" fill="currentColor"/></button><button v-else type="submit" class="button button-primary send-button" aria-label="发送" :disabled="chat.loading || !chat.draft.trim()"><ArrowUp :size="20"/></button></div></div></form>
      </div>
    </div>
    <dialog ref="deleteDialog" class="dialog" aria-labelledby="delete-chat-title" @cancel="deleting && $event.preventDefault()">
      <div class="dialog-body">
        <header class="dialog-header"><h2 id="delete-chat-title">删除会话</h2></header>
        <p>删除「{{ deleteTarget?.title }}」及其中的全部问答？</p>
        <footer class="dialog-footer">
          <button class="button button-secondary" type="button" autofocus :disabled="deleting" @click="deleteDialog?.close()">取消</button>
          <button class="button button-danger" type="button" :disabled="deleting" @click="confirmDelete">{{ deleting ? '正在删除…' : '删除会话' }}</button>
        </footer>
      </div>
    </dialog>
  </section>
</template>
