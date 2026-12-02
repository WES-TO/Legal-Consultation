<script setup lang="ts">
/**
 * 法律智能体会话抽屉：从右侧滑出，桌宠点开。
 *
 * 数据全在后端：打开时拉一次 state（历史 + 剩余次数），
 * 每发一条 chat 都会返回最新次数，所以这里不自己算配额。
 */
import { nextTick, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { agentState, agentClear, agentDeleteOne, type AgentMessage } from '@/api/client'
import { streamAgentChat } from '@/api/sse'

const props = defineProps<{ modelValue: boolean }>()
const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void }>()

const messages = ref<AgentMessage[]>([])
const input = ref('')
const sending = ref(false)
const loading = ref(false)
const configured = ref(true)
const remaining = ref<number | null>(null)
const dailyLimit = ref(30)
const listRef = ref<HTMLElement | null>(null)

const visible = ref(props.modelValue)
watch(() => props.modelValue, (v) => { visible.value = v; if (v) load() })
watch(visible, (v) => emit('update:modelValue', v))

async function load() {
  loading.value = true
  try {
    const s = await agentState()
    messages.value = s.messages
    configured.value = s.configured
    remaining.value = s.remaining
    dailyLimit.value = s.dailyLimit
    await scrollBottom()
  } catch (e) {
    ElMessage.error((e as Error).message)
  } finally {
    loading.value = false
  }
}

async function send() {
  const text = input.value.trim()
  if (!text || sending.value) return
  if (remaining.value === 0) {
    ElMessage.warning('今天的对话次数已用完，明天再来吧')
    return
  }

  const tempUserId = -Date.now()
  const tempAId = tempUserId - 1
  // 乐观插入：用户气泡 + 助手占位（内容为空时显示三点）
  messages.value.push({ id: tempUserId, role: 'user', content: text, created_at: '' })
  messages.value.push({ id: tempAId, role: 'assistant', content: '', created_at: '' })
  input.value = ''
  sending.value = true
  await scrollBottom()

  let acc = ''
  let failed = false
  try {
    await streamAgentChat(text, (e) => {
      if (e.delta) {
        acc += e.delta
        const m = messages.value.find((x) => x.id === tempAId)
        if (m) m.content = acc
        scrollBottom()
      } else if (e.done) {
        if (e.remaining !== undefined) remaining.value = e.remaining
        if (e.dailyLimit !== undefined) dailyLimit.value = e.dailyLimit
      } else if (e.error) {
        failed = true
        ElMessage.error(e.message || '智能体暂时无法回答')
      }
    })
  } catch (err) {
    failed = true
    ElMessage.error(err instanceof Error ? err.message : '网络异常')
  } finally {
    sending.value = false
    if (!acc) {
      // 一个字都没收到：撤掉两个气泡，把内容还给输入框（失败已由后端退还配额）
      messages.value = messages.value.filter((m) => m.id !== tempAId && m.id !== tempUserId)
      input.value = text
    } else if (failed) {
      // 答了一半断了：保留已收到的内容，不重试（否则会重复计次）
      ElMessage.warning('回答未完成')
    }
    await scrollBottom()
  }
}

async function clearAll() {
  try {
    await agentClear()
    messages.value = []
    ElMessage.success('对话记录已清空（已用次数不退还）')
  } catch (e) {
    ElMessage.error((e as Error).message)
  }
}

/** 删除单条（后端会把该轮问答一起软删）。临时消息（负 id）不能删，直接忽略。 */
async function deleteOne(m: AgentMessage) {
  if (m.id < 0) return
  try {
    await ElMessageBox.confirm('删除这一轮对话？', '删除', {
      type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消',
    })
  } catch { return }
  try {
    await agentDeleteOne(m.id)
    // 本地移除这一条；若是提问，后端连带删了回答，所以再拉一次以对齐
    await load()
    ElMessage.success('已删除')
  } catch (e) {
    ElMessage.error((e as Error).message)
  }
}

async function scrollBottom() {
  await nextTick()
  const el = listRef.value
  if (el) el.scrollTop = el.scrollHeight
}

function onEnter(e: KeyboardEvent) {
  if (e.shiftKey) return // Shift+Enter 换行
  e.preventDefault()
  send()
}
</script>

<template>
  <el-drawer
    v-model="visible"
    direction="rtl"
    size="400px"
    :with-header="false"
    class="agent-drawer"
  >
    <div class="wrap">
      <header class="head">
        <div class="title">
          <span class="dot" />
          <b>法宝</b>
        </div>
        <div class="head-right">
          <span v-if="remaining !== null" class="quota">今日剩 {{ remaining }}/{{ dailyLimit }}</span>
          <button type="button" class="icon-btn" title="清空对话" @click="clearAll">清空</button>
          <button type="button" class="icon-btn" title="关闭" @click="visible = false">✕</button>
        </div>
      </header>

      <el-alert
        v-if="!configured"
        type="warning" :closable="false" show-icon
        title="智能体未配置（缺少 DEEPSEEK_API_KEY）"
        class="mt"
      />

      <div ref="listRef" v-loading="loading" class="list">
        <div v-if="!messages.length && !loading" class="empty">
          <p>你好，我是法宝，你的法律助手。</p>
          <p class="sub">可以问我合同、劳动、婚姻、侵权这些法律问题。我只回答法律相关的内容。</p>
        </div>
        <div v-for="m in messages" :key="m.id" class="msg" :class="m.role">
          <!-- 流式：占位气泡先显示三点，delta 到达后逐字替换 -->
          <div v-if="m.role === 'assistant' && !m.content && sending" class="bubble typing">
            <span /><span /><span />
          </div>
          <template v-else>
            <div class="bubble">{{ m.content }}</div>
            <button
              v-if="m.id > 0"
              type="button"
              class="del-one"
              title="删除这一轮"
              aria-label="删除这一轮对话"
              @click.stop="deleteOne(m)"
            >×</button>
          </template>
        </div>
      </div>

      <footer class="foot">
        <el-input
          v-model="input"
          type="textarea"
          :rows="2"
          maxlength="2000"
          resize="none"
          placeholder="描述你的法律问题…（Enter 发送，Shift+Enter 换行）"
          :disabled="!configured || sending"
          @keydown.enter="onEnter"
        />
        <div class="foot-row">
          <span class="hint">仅供参考，不构成正式法律意见</span>
          <el-button
            type="primary" size="small" :loading="sending"
            :disabled="!input.trim() || !configured || remaining === 0"
            @click="send"
          >发送</el-button>
        </div>
      </footer>
    </div>
  </el-drawer>
</template>

<style scoped>
.wrap { display: flex; flex-direction: column; height: 100vh; margin: -20px; }
.head {
  display: flex; align-items: center; justify-content: space-between;
  padding: 14px 18px; border-bottom: 1px solid var(--rule, #e5e0d6);
}
.title { display: flex; align-items: center; gap: 8px; font-size: var(--fs-md, 16px); }
.dot { width: 8px; height: 8px; border-radius: 50%; background: var(--cinnabar, #b93a2b); box-shadow: 0 0 0 3px rgba(185,58,43,.15); }
.head-right { display: flex; align-items: center; gap: 10px; }
.quota { font-size: var(--fs-xs, 12px); color: var(--ink-3, #8a8580); }
.icon-btn {
  font: inherit; font-size: var(--fs-xs, 12px); cursor: pointer;
  background: transparent; border: 1px solid var(--rule-strong, #d5cfc2);
  border-radius: var(--r-1, 4px); padding: 2px 8px; color: var(--ink-2, #55504a);
}
.icon-btn:hover { border-color: var(--ink, #1f1d1a); color: var(--ink, #1f1d1a); }
.mt { margin: 10px 18px 0; }

.list { flex: 1; overflow-y: auto; padding: 16px 18px; display: flex; flex-direction: column; gap: 12px; }
.empty { color: var(--ink-3, #8a8580); text-align: center; margin-top: 40px; line-height: 1.8; }
.empty .sub { font-size: var(--fs-xs, 12px); }

.msg { display: flex; }
.msg.user { justify-content: flex-end; }
/* 单条删除：默认隐藏，hover 该条才出现 —— 常驻的小×会让本就不宽的抽屉更拥挤 */
.msg { position: relative; }
.del-one {
  align-self: center;
  opacity: 0; pointer-events: none;
  margin: 0 6px; width: 20px; height: 20px; line-height: 18px;
  font-size: 14px; cursor: pointer;
  background: transparent; color: var(--ink-3, #8a8580);
  border: 1px solid var(--rule-strong, #d5cfc2); border-radius: 50%;
  transition: opacity .15s, color .15s, border-color .15s;
}
.msg:hover .del-one { opacity: 1; pointer-events: auto; }
.del-one:hover { color: var(--cinnabar, #b93a2b); border-color: var(--cinnabar, #b93a2b); }
/* 用户消息靠右，按钮放到气泡左侧才不会顶到抽屉边缘 */
.msg.user .del-one { order: -1; }
.bubble {
  max-width: 85%; padding: 9px 13px; border-radius: 10px;
  font-size: var(--fs-sm, 14px); line-height: 1.7; white-space: pre-wrap; word-break: break-word;
}
.msg.user .bubble { background: var(--ink, #1f1d1a); color: #fff; border-bottom-right-radius: 3px; }
.msg.assistant .bubble { background: var(--wash, #f5f2ec); color: var(--ink, #1f1d1a); border-bottom-left-radius: 3px; }

/* 输入中三点动画 */
.typing { display: flex; gap: 4px; align-items: center; }
.typing span {
  width: 6px; height: 6px; border-radius: 50%; background: var(--ink-3, #8a8580);
  animation: blink 1.2s infinite ease-in-out;
}
.typing span:nth-child(2) { animation-delay: .2s; }
.typing span:nth-child(3) { animation-delay: .4s; }
@keyframes blink { 0%, 60%, 100% { opacity: .25; } 30% { opacity: 1; } }

.foot { padding: 12px 18px 16px; border-top: 1px solid var(--rule, #e5e0d6); }
.foot-row { display: flex; align-items: center; justify-content: space-between; margin-top: 8px; }
.hint { font-size: var(--fs-xs, 11px); color: var(--ink-3, #8a8580); }
</style>
