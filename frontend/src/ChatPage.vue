<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { ArrowUp, Bot, CheckCircle2, CircleAlert, Cpu, LoaderCircle, MessageSquare, Plus, Wrench } from '@lucide/vue'
import { ApiError, createApi } from './api'
import { useSession } from './session'
import type { ChatResult, ModelSettings } from './types'

const session = useSession()
const api = createApi(() => session.token)
const settings = ref<ModelSettings | null>(null)
const question = ref('')
const turns = ref<{ question: string; result?: ChatResult; error?: string }[]>([])
const busy = ref(false)
const transcript = ref<HTMLElement | null>(null)
let controller: AbortController | undefined
const examples = ['查询 ZH-A-000001 的设备状态', '设备故障诊断需要哪些现场资料？', '查询 ZH-A-000002 的所属车间']

onMounted(async () => {
  try { settings.value = await api.modelSettings() }
  catch { settings.value = null }
})
onBeforeUnmount(() => controller?.abort())

async function scrollToEnd() {
  await nextTick()
  if (transcript.value) transcript.value.scrollTop = transcript.value.scrollHeight
}

async function send() {
  const message = question.value.trim()
  if (!message || busy.value) return
  turns.value.push({ question: message })
  const index = turns.value.length - 1
  question.value = ''
  busy.value = true
  controller = new AbortController()
  void scrollToEnd()
  try {
    turns.value[index].result = await api.chat(message, controller.signal)
  } catch (error) {
    if (!controller.signal.aborted) {
      turns.value[index].error = error instanceof ApiError
        ? `${error.message}（请检查模型配置后重试）` : '问答请求失败，请稍后重试。'
    }
  } finally { busy.value = false; void scrollToEnd() }
}
</script>

<template>
  <section class="chat-page">
    <div class="page-heading"><div><h1>运维问答</h1><p>询问设备台账与运维知识，查看 AI 实际调用的工具。</p></div><button class="button button-secondary" :disabled="busy" @click="turns = []"><Plus :size="17"/>新问答</button></div>
    <div class="registry chat-panel">
      <header class="chat-header">
        <div class="model-provider-icon"><Bot :size="24"/></div>
        <div><strong>ZhivAI 运维助手</strong><small>只读工具查询 · 每条问题独立处理</small></div>
        <a class="chat-model-link" href="#models"><Cpu :size="16"/>{{ settings?.key_configured ? settings.chat_model : '配置模型' }}</a>
      </header>
      <div ref="transcript" class="chat-transcript" aria-live="polite">
        <div v-if="!turns.length" class="chat-empty">
          <div class="chat-empty-icon"><MessageSquare :size="30"/></div>
          <h2>今天想了解哪台设备？</h2>
          <p>可以查询设备状态、所属车间或检索运维资料。</p>
          <div class="chat-examples"><button v-for="example in examples" :key="example" class="button button-secondary" @click="question = example">{{ example }}</button></div>
        </div>
        <article v-for="(turn, index) in turns" :key="index" class="chat-turn">
          <div class="chat-question">{{ turn.question }}</div>
          <div class="chat-answer">
            <div class="chat-avatar"><Bot :size="19"/></div>
            <div class="chat-answer-body">
              <strong>ZhivAI</strong>
              <div v-if="turn.result" class="chat-answer-text">{{ turn.result.answer || '模型未返回文本。' }}</div>
              <div v-else-if="turn.error" class="model-feedback model-error" role="alert"><CircleAlert :size="17"/>{{ turn.error }}</div>
              <div v-else class="chat-pending"><LoaderCircle class="spin" :size="17"/>正在查询并生成回答…</div>
              <div v-if="turn.result?.tool_calls.length" class="chat-tools">
                <div class="chat-tools-heading"><Wrench :size="15"/>工具执行记录</div>
                <div v-for="call in turn.result.tool_calls" :key="call.call_id" class="chat-tool-row">
                  <CheckCircle2 v-if="call.ok" :size="16" class="result-ok"/><CircleAlert v-else :size="16" class="result-bad"/>
                  <span>{{ call.tool_name }}<small v-if="call.device_code"> · {{ call.device_code }}</small><small v-if="call.error"> · {{ call.error }}</small></span><small>{{ call.elapsed_ms.toFixed(0) }} ms</small>
                </div>
              </div>
              <small v-if="turn.result?.step_limit_reached" class="chat-limit">已达到工具调用轮数上限。</small>
            </div>
          </div>
        </article>
      </div>
      <form class="chat-composer" @submit.prevent="send">
        <textarea v-model="question" aria-label="输入运维问题" placeholder="输入设备编号或运维问题..." rows="2" maxlength="2000" :disabled="busy" @keydown.enter.exact.prevent="send"/>
        <button type="submit" class="button button-primary" :disabled="busy || !question.trim()"><ArrowUp :size="18"/>发送</button>
      </form>
    </div>
  </section>
</template>
