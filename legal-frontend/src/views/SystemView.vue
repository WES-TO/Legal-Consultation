<script setup lang="ts">
import { onMounted, ref } from 'vue'

import { getHealth, type HealthResult } from '@/api/client'

const h = ref<HealthResult | null>(null)
const err = ref<string | null>(null)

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

      <template v-else-if="h">
        <el-descriptions :column="2" border>
          <el-descriptions-item label="分析服务">
            <el-tag :type="h.ok ? 'success' : 'danger'" size="small">
              {{ h.ok ? '正常' : '异常' }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="Ollama">
            <el-tag :type="h.ollama.ok ? 'success' : 'danger'" size="small">
              {{ h.ollama.ok ? '正常' : '连不上' }}
            </el-tag>
            <span class="hint">{{ h.ollama.host }}</span>
          </el-descriptions-item>
          <el-descriptions-item label="默认模型">{{ h.model }}</el-descriptions-item>
          <el-descriptions-item label="单次生成上限">{{ h.num_predict }} token</el-descriptions-item>
        </el-descriptions>

        <h4>法条库</h4>
        <el-table :data="Object.entries(h.norms).map(([k, v]) => ({ k, ...v }))" size="small" border>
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
        <el-tag v-for="m in h.ollama.models" :key="m" class="mtag" effect="plain">{{ m }}</el-tag>

        <el-alert
          v-if="!h.ollama.ok"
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
