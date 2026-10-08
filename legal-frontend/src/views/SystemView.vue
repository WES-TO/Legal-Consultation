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
const queue = computed(() => analysis.value?.queue ?? null)
const quota = computed(() => analysis.value?.quota ?? null)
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
  <div class="page">
    <el-card shadow="never" class="card">
      <template #header>
        <div class="head-row">
          <b>系统状态</b>
          <el-button class="refresh" size="small" @click="load">刷新</el-button>
        </div>
      </template>

      <el-alert v-if="err" type="error" :closable="false" show-icon>
        <template #title>连不上分析服务：{{ err }}</template>
        <p class="hint">
          推荐用一键脚本：<code>scripts\start-all.bat</code>。
          手动起的话：<code>cd "B:\demo\Legal Consultation"</code> 然后
          <!-- ★ --host 127.0.0.1 不能省：这个服务没有鉴权，而 uvicorn 默认绑 0.0.0.0。
               这段文字就是别人照着敲的那一份，写成默认值等于把敞口留在文档里。 -->
          <code>.\.venv\Scripts\python.exe -m uvicorn api:app --host 127.0.0.1 --port 8000</code>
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
        <!-- 补上 size="small"：其余页面的 el-descriptions 都是 small，
             只有这里漏了，同一应用里出现两种单元格内边距 -->
        <el-descriptions :column="2" border size="small">
          <el-descriptions-item label="分析服务">
            <!-- success 现在是墨色、"异常"才是朱砂：正常态不需要颜色 -->
            <el-tag :type="analysis.ok ? 'success' : 'danger'" size="small">
              {{ analysis.ok ? '正常' : '异常' }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="Ollama">
            <el-tag v-if="ollama" :type="ollama.ok ? 'success' : 'danger'" size="small">
              {{ ollama.ok ? '正常' : '连不上' }}
            </el-tag>
            <span v-else class="hint">未知</span>
            <span class="hint num">{{ ollama?.host }}</span>
          </el-descriptions-item>
          <el-descriptions-item label="默认模型">{{ analysis.model || '—' }}</el-descriptions-item>
          <el-descriptions-item label="单次生成上限">
            <span class="num">{{ analysis.num_predict ?? '—' }}</span> token
          </el-descriptions-item>
          <!-- ★ 队列两格：**不用告警色**。串行是核显的物理限制，不是异常 ——
               给正常态上颜色，等真出问题时颜色就不起作用了。 -->
          <el-descriptions-item label="推理队列">
            <el-tag size="small" effect="plain">{{ queue?.running ? '占用中' : '空闲' }}</el-tag>
            <span v-if="queue?.waiting" class="hint">
              正在等 <b class="num">{{ queue.waiting }}</b> 人
            </span>
          </el-descriptions-item>
          <el-descriptions-item label="单次推理约">
            <span class="num">{{ queue?.per_request_s ?? '—' }}</span> 秒
            <span class="hint">历史实测的加权平均</span>
          </el-descriptions-item>
          <!-- ★ 额度要主动显示，不能只在撞上 429 时才让人知道：
               用户看到"今天还能问几次"，才会在快用完时自己改用本地模型；
               看不到的话，被拒的第一反应是"系统坏了"然后反复重试。 -->
          <el-descriptions-item label="云端额度">
            <template v-if="quota">
              <template v-if="quota.remaining === null">
                <el-tag size="small" effect="plain">不限</el-tag>
              </template>
              <template v-else>
                <span class="num">{{ quota.remaining }}</span> / {{ quota.limit }} 次
                <span class="hint">（今天已用 {{ quota.used }}）</span>
              </template>
            </template>
            <span v-else class="hint">未知</span>
          </el-descriptions-item>
        </el-descriptions>

        <p class="hint">
          这台机器**一次只能跑一个推理**（核显 + 单实例），所以同时提交会排队。
          排队的人会在咨询页看到"前面还有几人、大约多少秒"，不必反复点击 ——
          重复提交只会让你自己排到更后面。
        </p>

        <h4>法条库</h4>
        <el-table :data="norms" size="small" border>
          <el-table-column prop="k" label="模式" width="120" />
          <el-table-column label="条文数" width="120">
            <template #default="{ row }">
              <span class="num">{{ row.count }}</span>
            </template>
          </el-table-column>
          <el-table-column label="相关性门槛" width="140">
            <template #default="{ row }">
              <span class="num">{{ row.threshold }}</span>
            </template>
          </el-table-column>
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
.head-row {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
}
/* 刷新按钮推到最右（这一页没有按钮组，所以直接给按钮，不用包一层） */
.refresh {
  margin-left: auto;
}
.mt {
  margin-top: var(--sp-3);
}
.mtag {
  margin: 0 var(--sp-1) var(--sp-1) 0;
}
/* 二级小标题：字号 + 一根细线，和页面里其他标题是同一套语法 */
h4 {
  margin: var(--sp-5) 0 var(--sp-2);
  padding-bottom: var(--sp-1);
  border-bottom: 1px solid var(--rule);
  font-size: var(--fs-base);
  font-weight: 600;
  letter-spacing: 0.02em;
}
</style>
