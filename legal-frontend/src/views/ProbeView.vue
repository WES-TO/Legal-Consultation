<script setup lang="ts">
import { ref } from 'vue'
import { ElMessage } from 'element-plus'

import { probe } from '@/api/client'
import NormCard from '@/components/NormCard.vue'
import type { ProbeResult } from '@/api/types'

const q = ref('')
const mode = ref('auto')
const loading = ref(false)
const r = ref<ProbeResult | null>(null)

async function run() {
  const text = q.value.trim()
  if (!text) return
  loading.value = true
  try {
    r.value = await probe(text, mode.value)
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : String(e))
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="wrap">
    <el-card shadow="never" class="card">
      <template #header>
        <b>法条库探针</b>
        <span class="hint">
          <b>不调用模型</b>，秒回、免费。用来回答"这个问题库里到底有没有对得上的条文" ——
          扩库和调门槛时靠它。
        </span>
      </template>
      <el-input
        v-model="q"
        placeholder="输入一个问题，看检索能召回什么、分数离门槛差多少"
        @keydown.enter="run"
      >
        <template #append>
          <el-select v-model="mode" style="width: 120px">
            <el-option label="自动" value="auto" />
            <el-option label="民事" value="civil" />
            <el-option label="刑事" value="criminal" />
            <el-option label="程序" value="procedure" />
          </el-select>
          <el-button type="primary" :loading="loading" @click="run">检索</el-button>
        </template>
      </el-input>
    </el-card>

    <template v-if="r">
      <el-card shadow="never" class="card">
        <el-descriptions :column="4" size="small" border>
          <el-descriptions-item label="判定模式">
            {{ r.mode_label }}<span class="hint">（{{ r.mode_reason }}）</span>
          </el-descriptions-item>
          <el-descriptions-item label="检索最高分">
            <b :class="r.passed ? 'ok' : 'bad'">{{ r.top_score }}</b>
          </el-descriptions-item>
          <el-descriptions-item label="门槛 / 还差">
            {{ r.threshold }} / <b :class="r.passed ? 'ok' : 'bad'">{{ r.gap }}</b>
          </el-descriptions-item>
          <el-descriptions-item label="库里条文数">{{ r.loaded_count }}</el-descriptions-item>
        </el-descriptions>

        <el-alert
          class="mt"
          :type="r.passed ? 'success' : 'info'"
          :closable="false"
          show-icon
        >
          <template #title>
            <template v-if="r.passed">
              过门槛，系统会作答。下面列出的条文就是"可选法条"，模型只能从这里挑。
            </template>
            <template v-else>
              <b>未过门槛，系统会拒绝作答</b> —— 这是设计如此，不是故障。
              往上扩库，或往下调门槛。当前收录：{{ r.areas.join('、') }}
            </template>
          </template>
        </el-alert>
      </el-card>

      <el-card shadow="never" class="card">
        <template #header><b>候选条文（按分数降序，前 10 条）</b></template>
        <NormCard
          v-for="n in r.candidates"
          :key="n.id"
          :norm="n"
          :threshold="r.threshold"
        />
        <el-empty v-if="!r.candidates.length" description="一条都没召回到" :image-size="70" />
      </el-card>
    </template>
  </div>
</template>

<style scoped>
.wrap {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.card {
  border-radius: 10px;
}
.hint {
  color: var(--el-text-color-secondary);
  font-size: 12px;
  margin-left: 6px;
}
.ok {
  color: var(--el-color-success);
}
.bad {
  color: var(--el-color-danger);
}
.mt {
  margin-top: 12px;
}
</style>
