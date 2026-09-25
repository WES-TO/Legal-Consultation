<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { getHealth, type HealthResult } from '@/api/client'

/**
 * 系统状态页。
 *
 * ⚠️ 响应是**两层**的：`gateway` 是网关自己，`analysis` 是 Python 分析服务。
 * 这一页原先按**平的**结构读（`h.ollama` / `h.norms` / `h.model`），
 * 而实际契约里它们在 `h.analysis` 底下 —— 于是读到的全是 `undefined`，
 * `h.ollama.ok` 直接抛错，整页白屏。`vue-tsc` 救不了：接口只是类型断言。
 *
 * ⚠️ 而且 `analysis` 里的字段**只在 Python 活着时才有**：Python 挂掉时后端返回
 * `{ok:false, error, host, hint}`。所以必须先判 `analysis.ok` 再读字段，
 * 否则"服务挂了"这一页自己先崩 —— 而那正是最需要它正常工作的时候。
 */
const h = ref<HealthResult | null>(null)
const err = ref<string | null>(null)

const analysis = computed(() => h.value?.analysis ?? null)
const ollama = computed(() => analysis.value?.ollama ?? null)
const norms = computed(() =>
  Object.entries(analysis.value?.norms ?? {}).map(([k, v]) => ({ k, ...v })),
)

async function load() {
  err.value = null
  try {
    h.value = await getHealth()
  } catch (e) {
    err.value = e instanceof Error ? e.message : String(e)
  }
}

onMounted(load)
</script>

<template>
  <div class="wrap">
    <el-card shadow="never" class="card">
      <template #header>
        <b>系统状态</b>
        <el-button class="right" size="small" @click="load">刷新</el-button>
      </template>

      <el-alert v-if="err" type="error" :closable="false" show-icon>
        <template #title>连不上分析服务：{{ err }}</template>
        <p class="hint">
          请确认已启动：<code>cd "B:\demo\Legal Consultation"</code> 然后
          <code>.\.venv\Scripts\python.exe -m uvicorn api:app --port 8000</code>
        </p>
      </el-alert>

      <!-- Python 分析服务没起来：这时 analysis 里**没有** ollama/norms/model，
           必须先拦住，否则下面读字段就是 undefined.ok —— 页面在最该能用的时候崩掉 -->
      <el-alert
        v-else-if="analysis && !analysis.ok"
        type="error"
        :closable="false"
        show-icon
      >
        <template #title>分析服务（Python）不可用</template>
        <p class="hint">{{ analysis.error || '未返回原因' }}</p>
        <p v-if="analysis.hint" class="hint">{{ analysis.hint }}</p>
        <p class="hint">
          网关本身是通的（<code>:{{ h?.gateway?.port }}</code>），
          所以上面的前端页面能打开 —— 只是出不了分析结果。
        </p>
      </el-alert>

      <template v-else-if="analysis">
        <el-descriptions :column="2" border>
          <el-descriptions-item label="分析服务">
            <el-tag :type="analysis.ok ? 'success' : 'danger'" size="small">
              {{ analysis.ok ? '正常' : '异常' }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="Ollama">
            <el-tag v-if="ollama" :type="ollama.ok ? 'success' : 'danger'" size="small">
              {{ ollama.ok ? '正常' : '连不上' }}
            </el-tag>
            <span v-else class="hint">未知</span>
            <span class="hint">{{ ollama?.host }}</span>
          </el-descriptions-item>
          <el-descriptions-item label="默认模型">{{ analysis.model || '—' }}</el-descriptions-item>
          <el-descriptions-item label="单次生成上限">
            {{ analysis.num_predict ?? '—' }} token
          </el-descriptions-item>
        </el-descriptions>

        <h4>法条库</h4>
        <el-table :data="norms" size="small" border>
          <el-table-column prop="k" label="模式" width="120" />
          <el-table-column prop="count" label="条文数" width="120" />
          <el-table-column prop="threshold" label="相关性门槛" width="140" />
          <el-table-column label="说明">
            <template #default="{ row }">
              <span class="hint">
                {{ row.k === 'criminal'
                  ? '刑法全量 + 道交法「道路」定义'
                  : '民法典全量 + 劳动合同法 + 民间借贷规定' }}
              </span>
            </template>
          </el-table-column>
        </el-table>

        <h4>已安装模型</h4>
        <el-tag v-for="m in ollama?.models ?? []" :key="m" class="mtag" effect="plain">
          {{ m }}
        </el-tag>

        <el-alert
          v-if="ollama && !ollama.ok"
          class="mt"
          type="error"
          :closable="false"
          show-icon
        >
          <template #title>Ollama 未运行</template>
          <p class="hint">
            必须用 <code>scripts\start-ollama.ps1</code> 启动，<b>不要用托盘程序</b> ——
            托盘程序不认 <code>OLLAMA_MODELS</code>，会去 C 盘找模型（那里是空的）。
          </p>
        </el-alert>
      </template>
    </el-card>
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
.right {
  float: right;
}
.hint {
  color: var(--el-text-color-secondary);
  font-size: 12px;
  margin-left: 6px;
}
.mt {
  margin-top: 12px;
}
.mtag {
  margin: 0 6px 6px 0;
}
h4 {
  margin: 18px 0 8px;
  font-size: 14px;
}
code {
  background: var(--el-fill-color-light);
  padding: 1px 4px;
  border-radius: 3px;
}
</style>
