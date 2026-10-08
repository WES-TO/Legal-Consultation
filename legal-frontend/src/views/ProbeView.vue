<script setup lang="ts">
import { ref } from 'vue'
import { ElMessage } from 'element-plus'

import { probe } from '@/api/client'
import NormCard from '@/components/NormCard.vue'
import ScoreRuler from '@/components/ScoreRuler.vue'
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
  <div class="page">
    <el-card shadow="never" class="card">
      <template #header>
        <div class="sec">
          <b>法条库探针</b>
          <span class="hint">
            <b>不调用模型</b>，秒回、免费。用来回答"这个问题库里到底有没有对得上的条文" ——
            扩库和调门槛时靠它。
          </span>
        </div>
      </template>
      <!-- 按钮**不放进 el-input 的 #append 槽**：
           EP 有一条 `.el-input-group__append button.el-button` 规则把槽内按钮
           刷成"透明底 + 继承文字色"，主按钮放进去会显示成一个灰扑扑的
           像禁用一样的文字，而不是实心墨色按钮。 -->
      <div class="bar">
        <el-input
          v-model="q"
          class="q"
          placeholder="输入一个问题，看检索能召回什么、分数离门槛差多少"
          aria-label="探针问题"
          @keydown.enter="run"
        />
        <el-select v-model="mode" class="sel-mode" aria-label="问题类型">
          <el-option label="自动" value="auto" />
          <el-option label="民事" value="civil" />
          <el-option label="刑事" value="criminal" />
          <el-option label="程序" value="procedure" />
        </el-select>
        <el-button type="primary" :loading="loading" @click="run">检索</el-button>
      </div>
    </el-card>

    <template v-if="r">
      <el-card shadow="never" class="card">
        <el-descriptions :column="4" size="small" border>
          <el-descriptions-item label="判定模式">
            {{ r.mode_label }}<span class="hint">（{{ r.mode_reason }}）</span>
          </el-descriptions-item>
          <el-descriptions-item label="检索最高分">
            <b class="num" :class="r.passed ? 'ok' : 'bad'">{{ r.top_score }}</b>
          </el-descriptions-item>
          <el-descriptions-item label="门槛 / 还差">
            <span class="num">{{ r.threshold }}</span> /
            <b class="num" :class="r.passed ? 'ok' : 'bad'">{{ r.gap }}</b>
          </el-descriptions-item>
          <el-descriptions-item label="库里条文数">
            <span class="num">{{ r.loaded_count }}</span>
          </el-descriptions-item>
        </el-descriptions>

        <!-- 和法条卡片上用的是同一把尺：最高分离门槛差多少，一眼看得见距离 -->
        <ScoreRuler :score="r.top_score" :threshold="r.threshold" class="mt" />

        <!-- 过门槛给中性墨灰、未过门槛才给朱砂 —— 和上面的分数尺同一套语义。
             两个都调成灰的话，"过/没过"就只剩一个色阶的差别，看不出来。 -->
        <el-alert
          class="mt"
          :type="r.passed ? 'info' : 'warning'"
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
        <template #header>
          <div class="sec">
            <b>候选条文（按分数降序，前 10 条）</b>
          </div>
        </template>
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
.bar {
  display: flex;
  gap: var(--sp-2);
  align-items: center;
  flex-wrap: wrap;
}
.q {
  flex: 1;
  min-width: 260px;
}
.sel-mode {
  width: 120px;
}
/* 过门槛是墨色（"够了"不需要颜色），未过才是朱砂 */
.ok {
  color: var(--ink);
}
.bad {
  color: var(--cinnabar);
}
.mt {
  margin-top: var(--sp-3);
}
</style>
