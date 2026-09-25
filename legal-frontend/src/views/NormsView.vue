<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

import { listNorms, type NormListResult } from '@/api/client'

import NormCard from '@/components/NormCard.vue'

/**
 * 法条库浏览页。
 *
 * ⚠️ 这一页的接口是**只读的列表接口**，做的是"按条号/关键词**字面**筛选"，
 * **不是检索**。真正的 BM25 检索（同义词扩展 + 四层加权 + 门槛判定）在
 * Python 侧，走 /api/v1/search（见「法条库探针」页）。
 *
 * 两者的差别是**用户可感知**的，所以页面上必须写明：在这里搜「车祸」
 * 一条都匹配不到（法条原文里没有这两个字），而检索能靠同义词召回
 * 交通肇事罪条文。不写清楚，用户会以为"库里没有"。
 */

const mode = ref<'civil' | 'criminal'>('civil')
const q = ref('')
const pageSize = ref(20)
const page = ref(1)
const loading = ref(false)
const data = ref<NormListResult | null>(null)

const total = computed(() => data.value?.total ?? 0)
const items = computed(() => data.value?.items ?? [])

async function load() {
  loading.value = true
  try {
    data.value = await listNorms({
      mode: mode.value,
      q: q.value.trim(),
      limit: pageSize.value,
      offset: (page.value - 1) * pageSize.value,
    })
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : String(e))
    data.value = null
  } finally {
    loading.value = false
  }
}

/** 换模式要回到第 1 页 —— 否则从刑事切回民事时可能停在越界的页码上 */
watch(mode, () => {
  page.value = 1
  load()
})

/** 搜索结果变了也回第 1 页，同理 */
watch(q, () => {
  page.value = 1
})

function search() {
  page.value = 1
  load()
}

watch(page, load)

onMounted(load)
</script>

<template>
  <div class="wrap">
    <el-card shadow="never" class="card">
      <template #header>
        <b>法条库浏览</b>
        <span class="hint">
          按条号 / 关键词<b>字面</b>筛选，直接读法条文件，<b>不调模型</b>。
        </span>
      </template>

      <!--
        ★ 这段提示是这一页存在的前提，不是装饰。
          接口做的是字面匹配，和「检索」是两件事，两者结果会明显不同 ——
          不说明的话，用户会拿这里的"搜不到"去判断"库里没有"。
      -->
      <el-alert type="warning" :closable="false" show-icon class="notice">
        <template #title>这里是<b>字面筛选</b>，不是检索</template>
        <div class="notice-body">
          本页搜的是条号、正文、法规名、罪名与 tags 里的<b>子串</b>。真正的检索
          （同义词扩展 + 加权 + 相关性门槛）在 Python 侧，请用
          <router-link to="/probe">法条库探针</router-link>。
          <br />
          例：在这里搜「<code>彩礼</code>」<b>一条都匹配不到</b> ——
          民法典里没有"彩礼"二字，用的是"婚前财产""按照习俗给付的"。
          而检索能靠同义词召回《民法典》第 1063 条（实测 32.5 分，过门槛）。
        </div>
      </el-alert>

      <div class="bar">
        <el-radio-group v-model="mode">
          <el-radio-button value="civil">民事 · 1271 条</el-radio-button>
          <el-radio-button value="criminal">刑事 · 506 条</el-radio-button>
        </el-radio-group>

        <el-input
          v-model="q"
          placeholder="按条号或关键词筛选，如「第一百八十八条」「诉讼时效」"
          clearable
          class="search"
          @keydown.enter="search"
        >
          <template #append>
            <el-button :loading="loading" @click="search">筛选</el-button>
          </template>
        </el-input>
      </div>

      <div class="meta">
        <span v-if="data">
          共 <b>{{ total }}</b> 条　·　文件 <code>{{ data.norm_file }}</code>
        </span>
        <span v-if="q.trim()" class="filtering">（已按「{{ q.trim() }}」筛选）</span>
      </div>
    </el-card>

    <el-card v-loading="loading" shadow="never" class="card">
      <div v-if="items.length">
        <NormCard v-for="n in items" :key="n.id" :norm="n" />
      </div>
      <el-empty
        v-else-if="!loading"
        :description="
          q.trim()
            ? `没有条文包含「${q.trim()}」—— 注意这是字面匹配，试试「法条库探针」`
            : '这个库是空的'
        "
      />

      <el-pagination
        v-if="total > pageSize"
        v-model:current-page="page"
        :page-size="pageSize"
        :total="total"
        layout="prev, pager, next, jumper, total"
        class="pager"
      />
    </el-card>
  </div>
</template>

<style scoped>
.wrap {
  max-width: 960px;
  margin: 0 auto;
}
.card {
  margin-bottom: 12px;
}
.hint {
  margin-left: 8px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.notice {
  margin-bottom: 12px;
}
.notice-body {
  font-size: 12px;
  line-height: 1.7;
}
.notice-body code {
  background: var(--el-fill-color);
  padding: 0 4px;
  border-radius: 3px;
}
.bar {
  display: flex;
  gap: 12px;
  align-items: center;
  flex-wrap: wrap;
}
.search {
  flex: 1;
  min-width: 260px;
}
.meta {
  margin-top: 10px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.meta code {
  font-family: ui-monospace, monospace;
}
.filtering {
  margin-left: 6px;
}
.pager {
  margin-top: 12px;
  justify-content: center;
}
</style>
