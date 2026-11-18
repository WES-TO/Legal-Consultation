<script setup lang="ts">
/** 用户反馈：提交反馈 + 查看自己的反馈与管理员回复。 */
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { submitFeedback, listMyFeedback, type FeedbackItem } from '@/api/client'

const items = ref<FeedbackItem[]>([])
const content = ref('')
const sending = ref(false)
const loading = ref(false)

async function load() {
  loading.value = true
  try {
    items.value = (await listMyFeedback()).items
  } catch (e) {
    ElMessage.error((e as Error).message)
  } finally {
    loading.value = false
  }
}

async function send() {
  const text = content.value.trim()
  if (!text) return
  sending.value = true
  try {
    await submitFeedback(text)
    content.value = ''
    ElMessage.success('反馈已提交，感谢你的意见')
    await load()
  } catch (e) {
    ElMessage.error((e as Error).message)
  } finally {
    sending.value = false
  }
}

function fmt(ts: string): string {
  return ts ? ts.replace('T', ' ').slice(0, 16) : ''
}
onMounted(load)
</script>

<template>
  <div class="page">
    <el-card shadow="never" class="card">
      <template #header><b>意见反馈</b></template>
      <p class="hint">使用中遇到问题、或有改进建议，欢迎告诉我们。管理员会在管理端查看并回复。</p>
      <el-input
        v-model="content" type="textarea" :rows="4" maxlength="2000" show-word-limit
        placeholder="请描述你遇到的问题或建议…"
      />
      <div class="send-row">
        <el-button type="primary" :loading="sending" :disabled="!content.trim()" @click="send">提交反馈</el-button>
      </div>
    </el-card>

    <el-card v-loading="loading" shadow="never" class="card">
      <template #header>
        <div class="head-row"><b>我的反馈</b><el-button class="refresh" size="small" @click="load">刷新</el-button></div>
      </template>
      <el-empty v-if="!loading && !items.length" description="还没有提交过反馈" />
      <div v-else class="fb-list">
        <div v-for="f in items" :key="f.id" class="fb-item">
          <div class="fb-head">
            <span class="num">#{{ f.id }}</span>
            <span class="hint">{{ fmt(f.created_at) }}</span>
            <span class="chip" :class="f.status === 'handled' ? 'done' : ''">{{ f.status === 'handled' ? '已处理' : '待处理' }}</span>
          </div>
          <p class="fb-content">{{ f.content }}</p>
          <div v-if="f.reply" class="fb-reply"><b>管理员回复：</b>{{ f.reply }}</div>
        </div>
      </div>
    </el-card>
  </div>
</template>

<style scoped>
.hint { font-size: var(--fs-xs); color: var(--ink-3); }
.send-row { margin-top: var(--sp-3); display: flex; justify-content: flex-end; }
.head-row { display: flex; align-items: center; gap: var(--sp-2); }
.refresh { margin-left: auto; }
.fb-list { display: grid; gap: var(--sp-3); }
.fb-item { border: 1px solid var(--rule); border-radius: var(--r-2); padding: var(--sp-3); }
.fb-head { display: flex; align-items: center; gap: var(--sp-3); }
.fb-content { margin: var(--sp-2) 0 0; font-size: var(--fs-sm); line-height: 1.7; }
.fb-reply { margin-top: var(--sp-2); padding: var(--sp-2); background: var(--wash); border-left: 2px solid var(--ink); border-radius: var(--r-1); font-size: var(--fs-sm); line-height: 1.7; }
.chip { display: inline-block; font-size: var(--fs-xs); line-height: 18px; padding: 0 5px; border: 1px solid var(--rule-strong); border-radius: var(--r-1); color: var(--ink-3); }
.chip.done { color: var(--ink); border-color: var(--ink-3); }
</style>
