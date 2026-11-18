<script setup lang="ts">
/**
 * 历史记录：回看已经落盘的报告。
 *
 * 数据是**读现成的**，不是新造的 ——
 *   · 列表来自 `logs/audit.jsonl`（带 query / mode / model / passed 等元数据）
 *   · 正文来自 `out/<name>.md`
 * 两者由 `mvp/analyse.py` 的 `save()` 同时写出，一一对应。
 *
 * 所以这个页面**不加删除/编辑**：审计是 append-only 的，前端不该有写入口。
 */
import { onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'

import Mark from '@/components/Mark.vue'
import { listReports, listFavorites, addFavorite, removeFavorite } from '@/api/client'
import { unlockSeq } from '@/api/auth'
import type { ReportSummary } from '@/api/types'

const router = useRouter()

const rows = ref<ReportSummary[]>([])
const total = ref(0)
const page = ref(1)
const size = ref(20)
const keyword = ref('')
const loading = ref(false)

/** 当前用户已收藏的报告名集合（一次拉取，避免每行查一次） */
const favorited = ref<Set<string>>(new Set())
const favBusy = ref<Set<string>>(new Set())

async function load() {
  loading.value = true
  try {
    const r = await listReports({
      limit: size.value,
      offset: (page.value - 1) * size.value,
      q: keyword.value.trim(),
    })
    rows.value = r.items
    total.value = r.total
  } catch (e) {
    ElMessage.error((e as Error).message)
    rows.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
  // 收藏状态独立于列表加载：收藏接口出错也不影响历史记录显示
  try {
    favorited.value = new Set((await listFavorites()).items.map((i) => i.name))
  } catch { /* 收藏功能暂不可用时，星标不显示已收藏态 */ }
}

/** 列表页直接切换收藏，不进详情 */
async function toggleFav(row: ReportSummary) {
  const n = row.name
  if (!n || favBusy.value.has(n)) return
  const was = favorited.value.has(n)
  favBusy.value.add(n)
  try {
    if (was) {
      await removeFavorite(n)
      favorited.value.delete(n)
      ElMessage.success('已取消收藏')
    } else {
      await addFavorite(n)
      favorited.value.add(n)
      ElMessage.success('已收藏')
    }
  } catch (e) {
    ElMessage.error((e as Error).message)
  } finally {
    favBusy.value.delete(n)
  }
}

// 搜索要防抖：否则每敲一个字就打一次后端
let timer: number | undefined
function onSearchInput() {
  window.clearTimeout(timer)
  timer = window.setTimeout(() => {
    // debounce，但**不在这里调 load** —— 统一由 onSearch 走一遍页码归位
    onSearch()
  }, 300)
}

function onSearch() {
  window.clearTimeout(timer)
  page.value = 1
  load()
}

function onPage(p: number) {
  page.value = p
  load()
}

onMounted(load)

/**
 * 刚解锁成功 → 重取一次。
 *
 * 触发场景很具体：口令过期时进这一页会 401，列表被清成空的（上面的 catch），
 * 用户解锁之后如果没有这一步，看到的就是一个**没有任何解释的空列表** ——
 * 而"报告列表是空的"在这个系统里是会被当成"数据丢了"的。
 *
 * ⚠️ 这里不重载整页（App.vue 里刻意没这么做）：ConsultView 的案由在内存里，
 *   刷新就没了。所以由各页面自己订阅这个信号。
 */
watch(unlockSeq, load)

function open(row: ReportSummary) {
  router.push(`/report/${row.name}`)
}

/** 只到分钟，秒对回看没意义；顺便把 ISO 的 T 换成空格 */
function fmtTime(ts: string | null): string {
  if (!ts) return '—'
  return ts.replace('T', ' ').slice(0, 16)
}

function modeLabel(m: ReportSummary['mode']): string {
  // ⚠️ 早期 23 条记录没有 mode 字段（后加的），会回 null —— 必须兜住
  if (m === 'civil') return '民事'
  if (m === 'criminal') return '刑事'
  return '—'
}

/**
 * 把握度 → 标签类型。单调梯度，**只有「低」用朱砂**：
 * 配色的语义约定是"红 = 否定与风险"，把握度里真正该报警的只有最低那一档。
 * （与 ConsultView 里的映射保持一致。）
 */
function confType(c: string | null): 'success' | 'warning' | 'danger' | 'info' {
  if (c === '高') return 'success'
  if (c === '中') return 'info'
  if (c === '低') return 'danger'
  return 'info'
}
</script>

<template>
  <div class="page">
    <el-card shadow="never" class="card">
      <template #header>
        <div class="head-row">
          <b>历史记录</b>
          <span class="hint">共 <span class="num">{{ total }}</span> 份</span>
          <div class="head-tools">
            <el-input
              v-model="keyword"
              placeholder="按咨询内容搜索"
              clearable
              size="small"
              class="search"
              @input="onSearchInput"
              @keyup.enter="onSearch"
              @clear="onSearch"
            />
            <el-button size="small" :loading="loading" @click="onSearch">刷新</el-button>
          </div>
        </div>
      </template>

      <el-table
        v-loading="loading"
        :data="rows"
        row-key="name"
        size="small"
        class="table"
        @row-click="open"
      >
        <el-table-column label="生成时间" width="132">
          <template #default="{ row }">
            <span class="num">{{ fmtTime(row.ts) }}</span>
          </template>
        </el-table-column>

        <el-table-column label="咨询内容" min-width="300" show-overflow-tooltip>
          <template #default="{ row }">{{ row.query || '—' }}</template>
        </el-table-column>

        <el-table-column label="模式" width="72">
          <template #default="{ row }">{{ modeLabel(row.mode) }}</template>
        </el-table-column>

        <el-table-column label="把握" width="76">
          <template #default="{ row }">
            <el-tag
              v-if="row.confidence"
              size="small"
              :type="confType(row.confidence)"
              effect="plain"
            >
              {{ row.confidence }}
            </el-tag>
            <span v-else>—</span>
          </template>
        </el-table-column>

        <el-table-column label="闸门" width="86">
          <template #default="{ row }">
            <!-- 未通过不是故障，是系统按设计拒绝给结论；悬停能看到条数 -->
            <el-tooltip
              v-if="row.passed === false"
              :content="`结论被校验闸门拦下（${row.n_violations} 项）`"
            >
              <span class="gate">
                <Mark shape="cross" tone="cinnabar" />
                拦下
              </span>
            </el-tooltip>
            <span v-else-if="row.passed" class="gate">
              <Mark shape="check" tone="ink" />
              通过
            </span>
            <span v-else>—</span>
          </template>
        </el-table-column>

        <el-table-column label="罪名" width="130" show-overflow-tooltip>
          <template #default="{ row }">{{ row.charge || '—' }}</template>
        </el-table-column>

        <el-table-column label="耗时" width="70" align="right">
          <template #default="{ row }">
            <span class="num">
              {{ row.elapsed_s ? row.elapsed_s.toFixed(0) + 's' : '—' }}
            </span>
          </template>
        </el-table-column>

        <el-table-column label="收藏" width="62" align="center">
          <template #default="{ row }">
            <button
              type="button"
              class="fav-star"
              :class="{ on: favorited.has(row.name) }"
              :title="favorited.has(row.name) ? '取消收藏' : '收藏这份报告'"
              @click.stop="toggleFav(row)"
            >{{ favorited.has(row.name) ? '★' : '☆' }}</button>
          </template>
        </el-table-column>

        <template #empty>
          <el-empty
            :description="keyword ? '没有匹配的记录' : '还没有历史报告 —— 先去「法律咨询」提一个问题'"
          />
        </template>
      </el-table>

      <div v-if="total > size" class="pager">
        <el-pagination
          layout="prev, pager, next, jumper, total"
          :total="total"
          :page-size="size"
          :current-page="page"
          @current-change="onPage"
        />
      </div>
    </el-card>
  </div>
</template>

<style scoped>
/*
 * 本页只写"这一页特有"的样式。.page / .card / .hint / .num / .pager
 * 都在 style.css 里统一定义。
 */
.head-row {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  flex-wrap: wrap;
}
.head-tools {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: var(--sp-2);
}
.search {
  width: 220px;
}
.table :deep(.el-table__row) {
  cursor: pointer;
}
/* 闸门那一列：印记 + 文字 */
.gate {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
}
/* 收藏星标：未收藏空心、已收藏朱砂实心；点它不触发整行跳转 */
.fav-star {
  font: inherit; font-size: 19px; line-height: 1; cursor: pointer;
  background: transparent; border: none; padding: 2px 4px;
  color: var(--ink-4, #999);
  transition: color .15s, transform .15s;
}
.fav-star:hover { color: var(--cinnabar, #b93a2b); transform: scale(1.15); }
.fav-star.on { color: var(--cinnabar, #b93a2b); }
</style>
