<script setup lang="ts">
/** 我的收藏：列出当前用户收藏的分析报告，可取消收藏、点进详情。 */
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { listFavorites, removeFavorite, type FavoriteItem } from '@/api/client'

const router = useRouter()
const items = ref<FavoriteItem[]>([])
const loading = ref(false)

async function load() {
  loading.value = true
  try {
    items.value = (await listFavorites()).items
  } catch (e) {
    ElMessage.error((e as Error).message)
  } finally {
    loading.value = false
  }
}

function open(name: string) { router.push(`/report/${name}`) }

async function unfav(name: string) {
  try {
    await ElMessageBox.confirm('确定取消收藏这份报告吗？', '取消收藏', {
      type: 'warning', confirmButtonText: '取消收藏', cancelButtonText: '保留',
    })
  } catch { return }
  try {
    await removeFavorite(name)
    ElMessage.success('已取消收藏')
    await load()
  } catch (e) {
    ElMessage.error((e as Error).message)
  }
}

function fmt(ts: string | null | undefined): string {
  if (!ts) return '—'
  return ts.replace('T', ' ').slice(0, 16)
}
const MODE: Record<string, string> = { civil: '民事', criminal: '刑事', procedure: '程序' }

onMounted(load)
</script>

<template>
  <div class="page">
    <el-card v-loading="loading" shadow="never" class="card">
      <template #header>
        <div class="head-row">
          <b>我的收藏</b>
          <span class="hint">共 {{ items.length }} 份</span>
          <el-button class="refresh" size="small" @click="load">刷新</el-button>
        </div>
      </template>

      <el-empty v-if="!loading && !items.length" description="还没有收藏 — 在报告详情页点「收藏」即可加入" />
      <div v-else class="fav-list">
        <div v-for="it in items" :key="it.name" class="fav-item">
          <div class="fav-main" @click="open(it.name)">
            <span class="fav-title">{{ it.query || it.name }}</span>
            <span class="fav-meta num">{{ fmt(it.ts) }} · {{ MODE[it.mode || ''] || it.mode || '—' }}</span>
            <span v-if="it.deleted" class="chip" style="color:var(--cinnabar);border-color:var(--cinnabar)">已删除</span>
          </div>
          <el-button size="small" @click="unfav(it.name)">取消收藏</el-button>
        </div>
      </div>
    </el-card>
  </div>
</template>

<style scoped>
.head-row { display: flex; align-items: center; gap: var(--sp-2); }
.refresh { margin-left: auto; }
.fav-list { display: grid; gap: var(--sp-2); }
.fav-item {
  display: flex; align-items: center; gap: var(--sp-3);
  padding: var(--sp-3); border: 1px solid var(--rule); border-radius: var(--r-2);
}
.fav-item:hover { background: var(--wash); }
.fav-main { flex: 1; cursor: pointer; min-width: 0; display: flex; align-items: baseline; gap: var(--sp-3); flex-wrap: wrap; }
.fav-title { font-size: var(--fs-sm); color: var(--ink); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 60%; }
.fav-meta { font-size: var(--fs-xs); color: var(--ink-3); }
.chip { display: inline-block; font-size: var(--fs-xs); line-height: 18px; padding: 0 5px; border: 1px solid var(--rule-strong); border-radius: var(--r-1); }
</style>
