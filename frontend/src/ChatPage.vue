<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ArrowUp, ArrowUpRight, Activity, Bot, CheckCircle2, CircleAlert, Cpu, LoaderCircle, MessageSquare, Plus, Wrench, Search, BookOpen, MapPin } from '@lucide/vue'
import { createApi } from './api'
import { useChatHistory } from './chatHistory'
import { useSession } from './session'
import type { ModelSettings } from './types'

const session = useSession()
const api = createApi(() => session.token)
const settings = ref<ModelSettings | null>(null)
const chat = useChatHistory()
const transcript = ref<HTMLElement | null>(null)
let poll: ReturnType<typeof setInterval> | undefined
const examples = [
  { icon: Search, title: '查询真实空压机数据', prompt: '查询 ZH-M-000001 最近6小时历史监测数据并分析' },
  { icon: BookOpen, title: '故障诊断资料', prompt: '设备故障诊断需要哪些现场资料？' },
  { icon: MapPin, title: '控制模拟设备', prompt: '停止模拟循环水泵 ZH-S-000001，并查询状态' },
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

watch(() => [chat.activeId, chat.active?.turns.length, chat.busy], () => { void scrollToEnd() })

function formatTime(value: number) {
  return new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }).format(new Date(value))
}
</script>

<template>
  <section class="chat-page">
    <div class="page-heading"><div><h1>运维问答</h1><p>查询设备状态与运维知识。</p></div></div>
    <div class="chat-layout">
      <aside class="registry chat-history" aria-label="问答历史">
        <div class="chat-history-header"><button class="button button-primary new-chat-button" :disabled="chat.loading" @click="chat.newConversation()"><Plus :size="18"/>新问答</button><h2>问答历史</h2></div>
        <div v-if="chat.historyError" class="model-feedback model-error" role="alert">{{ chat.historyError }}<button class="text-button" @click="chat.refresh(true)">重试</button></div>
        <div class="chat-history-list">
          <button v-for="item in chat.history" :key="item.id" type="button" class="chat-history-item" :class="{ 'chat-history-active': item.id === chat.activeId }" :aria-current="item.id === chat.activeId ? 'true' : undefined" @click="chat.select(item.id)">
            <MessageSquare :size="15"/><span><strong>{{ item.title }}</strong><small>{{ chat.isPending(item) ? '正在回答…' : formatTime(item.updatedAt) }}</small></span>
            <LoaderCircle v-if="chat.isPending(item)" :size="15" class="spin"/>
          </button>
        </div>
      </aside>
      <div class="registry chat-panel">
      <header class="chat-header">
        <div class="model-provider-icon assistant-icon"><Activity :size="23"/></div>
        <div><strong>ZhivAI 运维助手</strong><small>设备查询 · 知识检索</small></div>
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
              <div v-if="turn.result" class="chat-answer-text">{{ turn.result.answer || '模型未返回文本。' }}</div>
              <div v-else-if="turn.status === 'failed'" class="model-feedback model-error" role="alert"><CircleAlert :size="17"/>{{ turn.error || '此前的回答未完成，请重新发送。' }}</div>
              <div v-else class="chat-pending"><LoaderCircle class="spin" :size="17"/>正在查询并生成回答…</div>
              <div v-if="turn.result?.tool_calls.length" class="chat-tools">
                <div class="chat-tools-heading"><Wrench :size="15"/>工具执行记录</div>
                <div v-for="call in turn.result.tool_calls" :key="call.call_id" class="chat-tool-row">
                  <CheckCircle2 v-if="call.ok" :size="16" class="result-ok"/><CircleAlert v-else :size="16" class="result-bad"/>
                  <span>{{ call.tool_name }}<small v-if="call.device_code"> · {{ call.device_code }}</small><small v-if="call.error"> · {{ call.error }}</small></span><small>{{ call.elapsed_ms.toFixed(0) }} ms</small>
                </div>
              </div>
              <small v-if="turn.result?.step_limit_reached" class="chat-limit">已达到工具调用轮数上限。</small>
              <small v-if="turn.source === 'browser_import'" class="chat-limit">已从旧版浏览器历史导入</small>
            </div>
          </div>
        </article>
      </div>
      <form class="chat-composer" @submit.prevent="send"><div class="composer-box">
        <textarea v-model="chat.draft" aria-label="输入运维问题" placeholder="输入设备编号或运维问题..." rows="2" maxlength="2000" :disabled="chat.busy || !chat.active" @keydown.enter.exact.prevent="send"/>
        <div class="composer-footer"><span>Enter 发送 · Shift + Enter 换行</span><button type="submit" class="button button-primary send-button" aria-label="发送" :disabled="chat.busy || chat.loading || !chat.draft.trim()"><ArrowUp :size="20"/></button></div></div></form>
      </div>
    </div>
  </section>
</template>
