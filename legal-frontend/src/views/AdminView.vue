<script setup lang="ts">
/**
 * 管理端分区（仅 admin）——按 admin-design/index.html 的版式与样式实现。
 * 侧栏七板块：全局统计 / 用户管理 / 报告治理 / 审计日志 / 额度与模型 / 服务健康 / 法条库治理。
 * 全部接真实 API；前端隐藏入口只是体验层，后端 /admin/** 会再验一次角色。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import {
  adminStats, adminListUsers, adminCreateUser, adminUpdateUser, adminDeleteUser,
  adminReports, adminSetOwner, adminDeleteReport, adminRestoreReport,
  adminAudit, adminModels, adminHealth, adminNorms,
  adminFavorites, adminFeedback, adminHandleFeedback,
  adminAgentChats, adminDeleteAgentChat, adminClearAgentChats, adminResetAgentQuota,
  type AdminChatItem,
} from '@/api/client'
import { currentUser } from '@/api/auth'
import type {
  AdminStats, AdminUser, AdminReport, AdminAuditItem, AdminNorm, ModelsResult,
} from '@/api/types'

const page = ref('overview')
const navs = [
  { id: 'overview', idx: '一', label: '全局统计' },
  { id: 'users', idx: '二', label: '用户管理' },
  { id: 'reports', idx: '三', label: '报告治理' },
  { id: 'audit', idx: '四', label: '审计日志' },
  { id: 'quota', idx: '五', label: '额度与模型' },
  { id: 'health', idx: '六', label: '服务健康' },
  { id: 'norms', idx: '七', label: '法条库治理' },
  { id: 'favorites', idx: '八', label: '收藏管理' },
  { id: 'feedback', idx: '九', label: '反馈管理' },
  { id: 'agent', idx: '十', label: '法宝管理' },
]

function go(id: string) {
  page.value = id
  load(id)
}

// ---- 一、全局统计 ----
const stats = ref<AdminStats | null>(null)
async function loadStats() {
  try { stats.value = await adminStats() } catch (e) { ElMessage.error((e as Error).message) }
}
const passRate = computed(() => {
  const s = stats.value
  if (!s || !s.totalReports) return '0.0%'
  return (s.gatePassed * 100 / s.totalReports).toFixed(1) + '%'
})
const maxMode = computed(() => {
  const s = stats.value
  if (!s || !s.totalReports) return 1
  return Math.max(1, ...Object.values(s.byMode))
})
const maxOwner = computed(() => {
  const s = stats.value
  if (!s || !s.totalReports) return 1
  return Math.max(1, ...Object.values(s.byOwner))
})
const MODE_LABEL: Record<string, string> = { civil: '民事', criminal: '刑事', procedure: '程序', unknown: '未知' }

// ---- 二、用户管理 ----
const users = ref<AdminUser[]>([])
const admins = computed(() => users.value.filter((u) => u.role === 'admin'))
const plainUsers = computed(() => users.value.filter((u) => u.role !== 'admin'))
const userQ = ref('')
const userState = ref('全部')
const filteredUsers = computed(() => plainUsers.value.filter((u) => {
  const okState = userState.value === '全部'
    || (userState.value === '启用' && u.enabled)
    || (userState.value === '停用' && !u.enabled)
  const q = userQ.value.trim().toLowerCase()
  const okQ = !q || u.username.toLowerCase().includes(q) || u.displayName.toLowerCase().includes(q)
  return okState && okQ
}))
async function loadUsers() {
  try { users.value = (await adminListUsers()).items } catch (e) { ElMessage.error((e as Error).message) }
}
const createVisible = ref(false)
const createForm = reactive({ username: '', password: '', role: 'user', displayName: '' })
async function submitCreate() {
  if (!createForm.username || !createForm.password) return
  try {
    await adminCreateUser({ ...createForm })
    ElMessage.success('用户已创建')
    createVisible.value = false
    await loadUsers()
  } catch (e) { ElMessage.error((e as Error).message) }
}
async function changeRole(row: AdminUser) {
  const next = row.role === 'admin' ? 'user' : 'admin'
  try { await adminUpdateUser(row.username, { role: next }); await loadUsers(); ElMessage.success('角色已更新') }
  catch (e) { ElMessage.error((e as Error).message) }
}
async function toggleEnabled(row: AdminUser) {
  try { await adminUpdateUser(row.username, { enabled: !row.enabled }); await loadUsers(); ElMessage.success('状态已更新') }
  catch (e) { ElMessage.error((e as Error).message) }
}
async function changePassword(row: AdminUser) {
  try {
    const { value } = await ElMessageBox.prompt(`为「${row.displayName}」设置新密码（至少 8 位）`, '修改密码', {
      inputType: 'password', inputPlaceholder: '新密码', confirmButtonText: '保存', cancelButtonText: '取消',
    })
    if (!value || value.length < 8) { ElMessage.warning('密码至少 8 位'); return }
    await adminUpdateUser(row.username, { password: value })
    ElMessage.success('密码已更新')
  } catch { /* 取消 */ }
}
async function removeUser(row: AdminUser) {
  try {
    await ElMessageBox.confirm(`确定删除用户「${row.displayName}」吗？会话会一并失效，不可撤销。`, '删除用户', {
      type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消',
    })
  } catch { return }
  try { await adminDeleteUser(row.username); await loadUsers(); ElMessage.success('用户已删除') }
  catch (e) { ElMessage.error((e as Error).message) }
}

// ---- 三、报告治理 ----
const reports = ref<AdminReport[]>([])
const reportQ = ref('')
const reportState = ref('正常')
const filteredReports = computed(() => reports.value.filter((r) => {
  const okState = reportState.value === '全部'
    || (reportState.value === '已删除' && r.deleted)
    || (reportState.value === '正常' && !r.deleted)
  const q = reportQ.value.trim().toLowerCase()
  return okState && (!q || r.name.toLowerCase().includes(q) || r.title.toLowerCase().includes(q))
}))
async function loadReports() {
  try { reports.value = (await adminReports()).items } catch (e) { ElMessage.error((e as Error).message) }
}
async function setOwner(row: AdminReport) {
  try {
    const { value } = await ElMessageBox.prompt(`把「${row.name}」的归属改为：`, '改归属', {
      inputValue: row.owner, confirmButtonText: '保存', cancelButtonText: '取消',
    })
    if (value === null) return
    await adminSetOwner(row.name, (value as string).trim())
    await loadReports()
    ElMessage.success('归属已更新')
  } catch { /* 取消 */ }
}
async function deleteReport(row: AdminReport) {
  try {
    await ElMessageBox.confirm(`确定删除报告「${row.name}」吗？可恢复。`, '删除报告', {
      type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消',
    })
  } catch { return }
  try { await adminDeleteReport(row.name); await loadReports(); ElMessage.success('已删除') }
  catch (e) { ElMessage.error((e as Error).message) }
}
async function restoreReport(row: AdminReport) {
  try { await adminRestoreReport(row.name); await loadReports(); ElMessage.success('已恢复') }
  catch (e) { ElMessage.error((e as Error).message) }
}

// ---- 四、审计日志 ----
const audits = ref<AdminAuditItem[]>([])
const auditQ = ref('')
const filteredAudits = computed(() => audits.value.filter((a) => {
  const q = auditQ.value.trim().toLowerCase()
  return !q || a.user.toLowerCase().includes(q) || a.query.toLowerCase().includes(q)
}))
async function loadAudit() {
  try { audits.value = (await adminAudit()).items } catch (e) { ElMessage.error((e as Error).message) }
}

// ---- 五、额度与模型 ----
const models = ref<ModelsResult | null>(null)
async function loadModels() {
  try { models.value = await adminModels() } catch (e) { ElMessage.error((e as Error).message) }
}

// ---- 六、服务健康 ----
const health = ref<Record<string, unknown> | null>(null)
async function loadHealth() {
  try { health.value = await adminHealth() } catch (e) { ElMessage.error((e as Error).message) }
}
const healthRows = computed(() => {
  if (!health.value) return []
  const g = health.value.gateway as { ok?: boolean; port?: number } | undefined
  const a = health.value.analysis as {
    ok?: boolean; ollama?: { ok?: boolean }; norms?: Record<string, { count: number; threshold: number }>; model?: string
  } | undefined
  return [
    { name: '网关', addr: `127.0.0.1:${g?.port ?? 8080}`, ok: !!g?.ok, note: '前端静态资源由网关托管' },
    { name: '分析内核', addr: '127.0.0.1:8000', ok: !!a?.ok, note: 'Python / FastAPI' },
    { name: 'Ollama', addr: '127.0.0.1:11434', ok: !!a?.ollama?.ok, note: '本地模型服务' },
    ...Object.entries(a?.norms ?? {}).map(([k, v]) => ({
      name: `法条库 · ${MODE_LABEL[k] || k}`, addr: `${v.count} 条`, ok: true, note: `门槛 ${v.threshold}`,
    })),
  ]
})

// ---- 七、法条库治理 ----
const normMode = ref('')
const normQ = ref('')
const norms = ref<AdminNorm[]>([])
async function loadNorms() {
  try { norms.value = (await adminNorms(normMode.value || 'all', normQ.value)).items }
  catch (e) { ElMessage.error((e as Error).message) }
}

/** 点击法条行 → 看完整原文 */
const normDetail = ref<AdminNorm | null>(null)
const normDetailVisible = ref(false)
function openNorm(n: AdminNorm) {
  normDetail.value = n
  normDetailVisible.value = true
}

// ---- 八、收藏管理 ----
const adminFavs = ref<Array<{ username: string; report_name: string; report_owner?: string; created_at: string }>>([])
async function loadAdminFavorites() {
  try { adminFavs.value = (await adminFavorites()).items } catch (e) { ElMessage.error((e as Error).message) }
}

// ---- 九、反馈管理 ----
type FeedbackRow = { id: number; username: string; content: string; status: string; reply: string; created_at: string; updated_at: string }
const adminFbs = ref<FeedbackRow[]>([])
async function loadAdminFeedback() {
  try { adminFbs.value = (await adminFeedback()).items } catch (e) { ElMessage.error((e as Error).message) }
}
async function handleFb(row: FeedbackRow) {
  try {
    const status = row.status === 'handled' ? 'open' : 'handled'
    await adminHandleFeedback(row.id, status, row.reply || '')
    row.status = status
    ElMessage.success(status === 'handled' ? '已标记处理' : '已重新打开')
  } catch (e) { ElMessage.error((e as Error).message) }
}
async function replyFb(row: FeedbackRow) {
  try {
    const { value } = await ElMessageBox.prompt('输入回复内容（用户可在自己的反馈页看到）', '回复反馈', {
      inputValue: row.reply, inputPlaceholder: '回复内容', confirmButtonText: '保存', cancelButtonText: '取消',
    })
    await adminHandleFeedback(row.id, row.status, (value as string || '').trim())
    row.reply = (value as string || '').trim()
    ElMessage.success('回复已保存')
  } catch { /* 取消 */ }
}

// ---- 十、法宝管理 ----
const agentItems = ref<AdminChatItem[]>([])
const agentTotal = ref(0)
const agentQuota = ref<Array<{ username: string; used: number }>>([])
const agentFilter = ref('')
/** 当前列表里被用户软删的条数（用于提示"共 N 条，其中 X 条已删"） */
const agentDeletedCount = computed(() => agentItems.value.filter((x) => !!x.deleted).length)

/** 点击某行看完整一轮问答（列表里只显示截断内容，这里是全文） */
const chatDetail = ref<{ q: string; a: string; user: string; time: string; deleted: boolean } | null>(null)
const chatDetailVisible = ref(false)
function openAgentChat(row: AdminChatItem) {
  const list = agentItems.value
  const idx = list.findIndex((x) => x.id === row.id)
  let q = ''
  let a = ''
  if (row.role === 'user') {
    q = row.content
    // 列表是 id 倒序：回答的 id 更大 → 在数组里更靠前
    for (let i = idx - 1; i >= 0; i--) {
      const x = list[i]
      if (x.username !== row.username) continue
      if (x.role === 'assistant') { a = x.content; break }
      if (x.role === 'user') break // 中间又夹了一个提问，说明这一轮的回答缺失
    }
  } else {
    a = row.content
    for (let i = idx + 1; i < list.length; i++) {
      const x = list[i]
      if (x.username !== row.username) continue
      if (x.role === 'user') { q = x.content; break }
      if (x.role === 'assistant') break
    }
  }
  chatDetail.value = { q, a, user: row.username, time: fmt(row.created_at), deleted: !!row.deleted }
  chatDetailVisible.value = true
}
async function loadAgent() {
  try {
    const d = await adminAgentChats(agentFilter.value.trim() || undefined, 200)
    agentItems.value = d.items
    agentTotal.value = d.total
    agentQuota.value = d.quotaToday
  } catch (e) { ElMessage.error((e as Error).message) }
}
async function delAgentChat(row: AdminChatItem) {
  try {
    await ElMessageBox.confirm('删除这条对话记录？不可恢复。', '删除记录', {
      type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消',
    })
  } catch { return }
  try {
    await adminDeleteAgentChat(row.id)
    agentItems.value = agentItems.value.filter((x) => x.id !== row.id)
    agentTotal.value = Math.max(0, agentTotal.value - 1)
    ElMessage.success('已删除')
  } catch (e) { ElMessage.error((e as Error).message) }
}
async function clearAgentUser(username: string) {
  try {
    await ElMessageBox.confirm(`清空「${username}」的全部对话记录？配额不会被退还。`, '清空某用户记录', {
      type: 'warning', confirmButtonText: '清空', cancelButtonText: '取消',
    })
  } catch { return }
  try {
    const r = await adminClearAgentChats(username)
    ElMessage.success(`已清除 ${r.deleted} 条`)
    await loadAgent()
  } catch (e) { ElMessage.error((e as Error).message) }
}
async function resetAgentQuota(username: string) {
  try {
    await ElMessageBox.confirm(`把「${username}」今天的对话次数重置为 0？`, '重置配额', {
      type: 'warning', confirmButtonText: '重置', cancelButtonText: '取消',
    })
  } catch { return }
  try {
    await adminResetAgentQuota(username)
    ElMessage.success('已重置')
    await loadAgent()
  } catch (e) { ElMessage.error((e as Error).message) }
}

const LOADERS: Record<string, () => Promise<void>> = {
  overview: loadStats, users: loadUsers, reports: loadReports,
  audit: loadAudit, quota: loadModels, health: loadHealth, norms: loadNorms,
  favorites: loadAdminFavorites, feedback: loadAdminFeedback, agent: loadAgent,
}
function load(id: string) {
  const fn = LOADERS[id]
  if (fn) fn()
}
onMounted(() => {
  loadStats()
  loadUsers()
})

function fmt(ts: string | null): string {
  if (!ts) return '—'
  return ts.replace('T', ' ').slice(0, 16)
}
/** 评委账号完全只读：任何操作都不可用 */
function isJudge(u: AdminUser): boolean {
  return u.username === 'judge_user' || u.username === 'judge_admin'
}
</script>

<template>
  <div class="shell">
    <div class="admin-title">
      <b>管理端</b>
      <span>当前管理员：{{ currentUser }}</span>
    </div>

    <div class="grid">
      <aside class="side">
        <div class="side-title">管　理</div>
        <button
          v-for="n in navs" :key="n.id"
          :class="{ active: page === n.id }"
          @click="go(n.id)"
        >
          <span class="idx">{{ n.idx }}</span>{{ n.label }}
        </button>
      </aside>

      <main>
        <!-- 一、全局统计 -->
        <section v-show="page === 'overview'" class="panel active">
          <div class="panel-head"><b>全局统计</b><div class="tools"><button class="btn" @click="loadStats">刷新</button></div></div>
          <div class="panel-body">
            <div v-if="stats" class="kpis">
              <div class="kpi"><div class="k">报告总数</div><div class="v num">{{ stats.totalReports }}</div><div class="s">含历史归档</div></div>
              <div class="kpi"><div class="k">在册用户</div><div class="v num">{{ stats.totalUsers }}</div><div class="s">启用 {{ stats.enabledUsers }} · 停用 {{ stats.totalUsers - stats.enabledUsers }}</div></div>
              <div class="kpi"><div class="k">门槛通过率</div><div class="v num">{{ passRate }}</div><div class="s">{{ stats.gatePassed }} / {{ stats.totalReports }} 份</div></div>
              <div class="kpi"><div class="k">累计违规项</div><div class="v num">{{ stats.totalViolations }}</div><div class="s">闸门拦下的报告</div></div>
            </div>
            <div v-if="stats" class="two">
              <div>
                <h4>报告模式分布</h4>
                <div class="bar-row" v-for="(n, mode) in stats.byMode" :key="mode">
                  <span>{{ MODE_LABEL[mode] || mode }}</span>
                  <span class="bar"><i :style="{ width: (n * 100 / maxMode) + '%' }"></i></span>
                  <span class="val num">{{ n }} 份</span>
                </div>
                <h4 class="mt">用户使用量</h4>
                <div class="bar-row" v-for="(n, owner) in stats.byOwner" :key="owner">
                  <span>{{ owner }}</span>
                  <span class="bar"><i class="soft" :style="{ width: (n * 100 / maxOwner) + '%' }"></i></span>
                  <span class="val num">{{ n }} 份</span>
                </div>
              </div>
              <div>
                <h4>每日报告量</h4>
                <div class="spark" aria-label="每日报告量">
                  <div v-for="(n, day) in stats.byDay" :key="day"
                    :style="{ height: Math.max(6, n * 100 / Math.max(1, ...Object.values(stats.byDay))) + '%' }"></div>
                </div>
                <div class="spark-labels">
                  <span v-for="(_n, day) in stats.byDay" :key="day">{{ day.slice(5) }}</span>
                </div>
                <p class="hint mt">按审计日志统计；核显单实例，同时提交会排队。</p>
              </div>
            </div>
          </div>
        </section>

        <!-- 二、用户管理 -->
        <section v-show="page === 'users'" class="panel">
          <div class="panel-head"><b>用户管理</b><div class="tools"><button class="btn btn-solid" @click="createVisible = true">新增用户</button><button class="btn" @click="loadUsers">刷新</button></div></div>
          <div class="panel-body">
            <h4 class="subhead">管理员 <span class="num subcount">{{ admins.length }}</span></h4>
            <div class="table-wrap">
              <table>
                <thead><tr><th>用户名</th><th>显示名</th><th>状态</th><th>创建时间</th><th>最近更新</th><th style="text-align:right">操作</th></tr></thead>
                <tbody>
                  <tr v-for="u in admins" :key="u.username">
                    <td class="num">{{ u.username }}</td><td>{{ u.displayName }}</td>
                    <td>{{ u.enabled ? '启用' : '停用' }}</td>
                    <td class="num">{{ fmt(u.createdAt) }}</td><td class="num">{{ fmt(u.updatedAt) }}</td>
                    <td><div class="actions" style="justify-content:flex-end">
                      <button class="btn" :disabled="isJudge(u) || u.username !== currentUser" :title="isJudge(u) ? '评委账号不可修改' : (u.username === currentUser ? '' : '只有本人能改密')" @click="changePassword(u)">改密</button><span class="sep"></span>
                      <button class="btn" :disabled="isJudge(u) || u.username === currentUser || u.username === 'admin'" :title="isJudge(u) ? '评委账号不可修改' : (u.username === 'admin' ? '最高管理员不可降级' : (u.username === currentUser ? '不能降级自己' : '降为用户'))" @click="changeRole(u)">降为用户</button><span class="sep"></span>
                      <button class="btn btn-danger" :disabled="isJudge(u) || u.username === currentUser || u.username === 'admin'" :title="isJudge(u) ? '评委账号不可删除' : (u.username === 'admin' ? '最高管理员不可删除' : (u.username === currentUser ? '不能删除自己' : '删除管理员'))" @click="removeUser(u)">删除</button>
                    </div></td>
                  </tr>
                </tbody>
              </table>
            </div>

            <h4 class="subhead mt-lg">用户 <span class="num subcount">{{ plainUsers.length }}</span></h4>
            <div class="filters">
              <label>状态</label>
              <select v-model="userState"><option>全部</option><option>启用</option><option>停用</option></select>
              <input v-model="userQ" type="search" placeholder="搜索用户名 / 显示名" />
            </div>
            <div class="table-wrap">
              <table>
                <thead><tr><th>用户名</th><th>显示名</th><th>状态</th><th>创建时间</th><th>最近更新</th><th style="text-align:right">操作</th></tr></thead>
                <tbody>
                  <tr v-for="u in filteredUsers" :key="u.username">
                    <td class="num">{{ u.username }}</td><td>{{ u.displayName }}</td>
                    <td><span v-if="u.enabled">启用</span><span v-else class="chip" style="color:var(--ink-3)">停用</span></td>
                    <td class="num">{{ fmt(u.createdAt) }}</td><td class="num">{{ fmt(u.updatedAt) }}</td>
                    <td><div class="actions" style="justify-content:flex-end">
                      <button class="btn" :disabled="isJudge(u)" :title="isJudge(u) ? '评委账号不可修改' : ''" @click="changePassword(u)">改密</button><span class="sep"></span>
                      <button class="btn" :disabled="isJudge(u)" :title="isJudge(u) ? '评委账号不可修改' : ''" @click="changeRole(u)">升为管理员</button><span class="sep"></span>
                      <button class="btn" :disabled="isJudge(u)" :title="isJudge(u) ? '评委账号不可修改' : ''" @click="toggleEnabled(u)">{{ u.enabled ? '禁用' : '启用' }}</button><span class="sep"></span>
                      <button class="btn btn-danger" :disabled="isJudge(u)" :title="isJudge(u) ? '评委账号不可删除' : ''" @click="removeUser(u)">删除</button>
                    </div></td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </section>

        <!-- 三、报告治理 -->
        <section v-show="page === 'reports'" class="panel">
          <div class="panel-head"><b>报告治理</b><div class="tools"><button class="btn" @click="loadReports">刷新</button></div></div>
          <div class="panel-body">
            <div class="filters">
              <label>状态</label>
              <select v-model="reportState"><option>正常</option><option>已删除</option><option>全部</option></select>
              <input v-model="reportQ" type="search" placeholder="搜索报告名 / 标题" />
            </div>
            <div class="table-wrap">
              <table>
                <thead><tr><th>报告名</th><th>归属人</th><th>模式</th><th>门槛</th><th>创建时间</th><th>状态</th><th style="text-align:right">操作</th></tr></thead>
                <tbody>
                  <tr v-for="r in filteredReports" :key="r.name">
                    <td class="num">{{ r.name }}</td>
                    <td class="num">{{ r.owner || '（无归属）' }}</td>
                    <td>{{ MODE_LABEL[r.mode] || r.mode || '—' }}</td>
                    <td><span v-if="r.passed === true" class="chip">通过</span><span v-else-if="r.passed === false" class="chip" style="color:var(--cinnabar);border-color:var(--cinnabar)">未过</span><span v-else>—</span></td>
                    <td class="num">{{ fmt(r.ts) }}</td>
                    <td><span v-if="r.deleted" class="chip" style="color:var(--cinnabar);border-color:var(--cinnabar)">已删除</span><span v-else>正常</span></td>
                    <td><div class="actions" style="justify-content:flex-end">
                      <button class="btn" @click="setOwner(r)">改归属</button><span class="sep"></span>
                      <button v-if="r.deleted" class="btn" @click="restoreReport(r)">恢复</button>
                      <button v-else class="btn btn-danger" @click="deleteReport(r)">删除</button>
                    </div></td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </section>

        <!-- 四、审计日志 -->
        <section v-show="page === 'audit'" class="panel">
          <div class="panel-head"><b>审计日志</b><div class="tools"><button class="btn" @click="loadAudit">刷新</button></div></div>
          <div class="panel-body">
            <div class="filters">
              <label>用户 / 内容</label>
              <input v-model="auditQ" type="search" placeholder="搜索用户 / 咨询内容" />
            </div>
            <div class="table-wrap">
              <table>
                <thead><tr><th>时间</th><th>用户</th><th>动作</th><th>对象</th><th>耗时</th><th>结果</th></tr></thead>
                <tbody>
                  <tr v-for="(a, i) in filteredAudits" :key="i">
                    <td class="num">{{ fmt(a.ts) }}</td>
                    <td class="num">{{ a.user }}</td>
                    <td>{{ a.action }}</td>
                    <td class="clamp" :title="a.query">{{ a.query || '—' }}</td>
                    <td class="num">{{ a.elapsed_s != null ? a.elapsed_s.toFixed(1) + ' s' : '—' }}</td>
                    <td><span v-if="a.passed === true" class="chip">通过</span><span v-else-if="a.passed === false" class="chip" style="color:var(--cinnabar);border-color:var(--cinnabar)">未过门槛</span><span v-else>—</span></td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </section>

        <!-- 五、额度与模型 -->
        <section v-show="page === 'quota'" class="panel">
          <div class="panel-head"><b>额度与模型</b><div class="tools"><button class="btn" @click="loadModels">刷新</button></div></div>
          <div class="panel-body">
            <template v-if="models">
              <div class="two">
                <div>
                  <h4>今日云端额度</h4>
                  <p style="margin:0;font-size:var(--fs-md)">
                    <span class="num" style="font-size:var(--fs-xl);font-weight:600">{{ models.local_per_request_s ? '—' : models.cloud.configured ? '已配置' : '未配置' }}</span>
                    <span class="hint"> / 云端</span>
                  </p>
                  <div class="hint mt">供应商连通：{{ models.cloud.ok ? '正常' : (models.cloud.error || '不可用') }}</div>
                </div>
                <div>
                  <h4>可用模型</h4>
                  <div class="table-wrap">
                    <table><tbody>
                      <tr v-for="m in models.models" :key="m.id">
                        <td>{{ m.tier }}</td><td class="num">{{ m.model }}</td>
                        <td><span class="chip" :style="!m.available ? 'color:var(--ink-3)' : ''">{{ m.available ? '可用' : '不可用' }}</span></td>
                      </tr>
                    </tbody></table>
                  </div>
                </div>
              </div>
              <h4 class="mt">模型档位</h4>
              <div class="table-wrap">
                <table>
                  <thead><tr><th>档位</th><th>模型</th><th>提供方</th><th>说明</th><th>状态</th></tr></thead>
                  <tbody>
                    <tr v-for="m in models.models" :key="m.id">
                      <td>{{ m.tier }}</td><td class="num">{{ m.model }}</td><td>{{ m.provider }}</td>
                      <td>{{ m.label }}</td>
                      <td><span class="chip" :style="!m.available ? 'color:var(--ink-3)' : ''">{{ m.available ? '开放' : '不可用' }}</span></td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </template>
            <el-empty v-else description="模型目录读不出来" />
          </div>
        </section>

        <!-- 六、服务健康 -->
        <section v-show="page === 'health'" class="panel">
          <div class="panel-head"><b>服务健康</b><div class="tools"><button class="btn" @click="loadHealth">刷新</button></div></div>
          <div class="panel-body">
            <div class="table-wrap">
              <table>
                <thead><tr><th>服务</th><th>地址</th><th>状态</th><th>说明</th></tr></thead>
                <tbody>
                  <tr v-for="h in healthRows" :key="h.name">
                    <td>{{ h.name }}</td><td class="num">{{ h.addr }}</td>
                    <td><span class="chip" :style="h.ok ? '' : 'color:var(--cinnabar);border-color:var(--cinnabar)'">{{ h.ok ? '正常' : '不可用' }}</span></td>
                    <td>{{ h.note }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </section>

        <!-- 七、法条库治理 -->
        <section v-show="page === 'norms'" class="panel">
          <div class="panel-head"><b>法条库治理</b><div class="tools"><button class="btn" @click="loadNorms">刷新</button></div></div>
          <div class="panel-body">
            <div class="filters">
              <label>模式</label>
              <select v-model="normMode" @change="loadNorms"><option value="">全部</option><option value="civil">民事</option><option value="criminal">刑事</option><option value="procedure">程序</option></select>
              <input v-model="normQ" type="search" placeholder="条文号 / 关键词" @keyup.enter="loadNorms" />
            </div>
            <div class="norm-list">
              <button v-for="n in norms" :key="n.id" type="button" class="norm-item" @click="openNorm(n)">
                <div class="norm-item-head">
                  <span class="norm-no num">{{ n.short }} {{ n.no }}</span>
                  <span class="norm-law">{{ n.law }}</span>
                  <span class="norm-arrow">›</span>
                </div>
                <p class="norm-text">{{ n.text }}</p>
                <div class="norm-foot">
                  <span v-for="t in n.tags" :key="t" class="tag-mini">{{ t }}</span>
                  <span class="norm-date num">{{ n.effective_from || '—' }}</span>
                </div>
              </button>
            </div>
            <p class="hint mt">共 {{ norms.length }} 条（当前筛选）。点击任意一条查看完整原文。</p>
          </div>
        </section>

        <!-- 八、收藏管理 -->
        <section v-show="page === 'favorites'" class="panel">
          <div class="panel-head"><b>收藏管理</b><div class="tools"><button class="btn" @click="loadAdminFavorites">刷新</button></div></div>
          <div class="panel-body">
            <p class="hint mb">用户收藏的报告一览（收藏是用户级：同一份报告不同用户各自收藏）。</p>
            <div class="table-wrap">
              <table>
                <thead><tr><th>收藏人</th><th>报告名</th><th>报告归属</th><th>收藏时间</th></tr></thead>
                <tbody>
                  <tr v-for="(f, i) in adminFavs" :key="i">
                    <td class="num">{{ f.username }}</td>
                    <td class="num">{{ f.report_name }}</td>
                    <td class="num">{{ f.report_owner || '—' }}</td>
                    <td class="num">{{ fmt(f.created_at) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <el-empty v-if="!adminFavs.length" description="还没有用户收藏报告" />
          </div>
        </section>

        <!-- 九、反馈管理 -->
        <section v-show="page === 'feedback'" class="panel">
          <div class="panel-head"><b>反馈管理</b><div class="tools"><button class="btn" @click="loadAdminFeedback">刷新</button></div></div>
          <div class="panel-body">
            <p class="hint mb">共 {{ adminFbs.length }} 条反馈。可标记处理状态、回复（用户在其反馈页可见）。</p>
            <div v-for="f in adminFbs" :key="f.id" class="fb-card">
              <div class="fb-head">
                <span class="num">#{{ f.id }}</span>
                <span class="num">{{ f.username }}</span>
                <span class="hint">{{ fmt(f.created_at) }}</span>
                <span class="chip" :style="f.status === 'handled' ? '' : 'color:var(--cinnabar);border-color:var(--cinnabar)'">{{ f.status === 'handled' ? '已处理' : '待处理' }}</span>
              </div>
              <p class="fb-text">{{ f.content }}</p>
              <p v-if="f.reply" class="fb-reply">回复：{{ f.reply }}</p>
              <div class="fb-actions">
                <button class="btn" @click="handleFb(f)">{{ f.status === 'handled' ? '重新打开' : '标记处理' }}</button>
                <button class="btn" @click="replyFb(f)">{{ f.reply ? '修改回复' : '回复' }}</button>
              </div>
            </div>
            <el-empty v-if="!adminFbs.length" description="还没有用户反馈" />
          </div>
        </section>

        <!-- 十、法宝管理 -->
        <section v-show="page === 'agent'" class="panel">
          <div class="panel-head">
            <b>法宝管理</b>
            <div class="tools">
              <input v-model="agentFilter" class="sel" placeholder="按用户名筛选" style="width:150px" @keyup.enter="loadAgent" />
              <button class="btn" @click="loadAgent">查询</button>
              <button class="btn" @click="loadAgent">刷新</button>
            </div>
          </div>
          <div class="panel-body">
            <p class="hint mb">
              共 {{ agentTotal }} 条对话记录<template v-if="agentDeletedCount">（其中 <b class="num">{{ agentDeletedCount }}</b> 条已被用户删除，划线显示）</template>。
              配额每天每人 30 次，与记录分开计数。
            </p>

            <div v-if="agentQuota.length" class="quota-cloud">
              <span class="hint">今日额度：</span>
              <span v-for="q in agentQuota" :key="q.username" class="qchip">
                <b class="num">{{ q.username }}</b>
                <span class="num">{{ q.used }}/30</span>
                <button class="mini" title="重置为 0" @click="resetAgentQuota(q.username)">重置</button>
                <button class="mini" title="清空该用户记录" @click="clearAgentUser(q.username)">清空</button>
              </span>
            </div>

            <div class="table-wrap">
              <table>
                <thead><tr><th style="width:60px">#</th><th style="width:110px">用户</th><th style="width:70px">角色</th><th>内容</th><th style="width:130px">时间</th><th style="width:60px">操作</th></tr></thead>
                <tbody>
                  <tr v-for="row in agentItems" :key="row.id" :class="{ 'is-deleted': row.deleted }" class="clickable" @click="openAgentChat(row)">
                    <td class="num">{{ row.id }}</td>
                    <td class="num">{{ row.username }}</td>
                    <td>
                      <span class="chip" :style="row.role === 'user' ? '' : 'color:var(--ink-3)'">{{ row.role === 'user' ? '提问' : '回答' }}</span>
                      <span v-if="row.deleted" class="chip del-tag">用户已删</span>
                    </td>
                    <td class="agent-cell" :class="{ strike: row.deleted }">{{ row.content }}</td>
                    <td class="num">{{ fmt(row.created_at) }}</td>
                    <td><button class="mini" @click.stop="delAgentChat(row)">删除</button></td>
                  </tr>
                </tbody>
              </table>
            </div>
            <el-empty v-if="!agentItems.length" description="还没有对话记录" />
          </div>
        </section>

        <!-- 查看完整一轮问答 -->
        <el-dialog v-model="chatDetailVisible" title="对话全文" width="min(720px, 94vw)" align-center>
          <template v-if="chatDetail">
            <div class="detail-meta">
              <span class="num">{{ chatDetail.user }}</span>
              <span class="num">{{ chatDetail.time }}</span>
              <span v-if="chatDetail.deleted" class="chip del-tag">用户已删除</span>
            </div>
            <div class="detail-block">
              <div class="detail-label">用户提问</div>
              <div class="detail-body">{{ chatDetail.q || '（这一轮的问题不存在或已被删除）' }}</div>
            </div>
            <div class="detail-block">
              <div class="detail-label">法宝回答</div>
              <div class="detail-body">{{ chatDetail.a || '（这一轮没有回答，可能当时调用失败）' }}</div>
            </div>
          </template>
        </el-dialog>
      </main>
    </div>

    <!-- 新增用户弹层 -->
    <el-dialog v-model="createVisible" title="新增用户" width="min(440px, 94vw)" class="admin-dialog">
      <p class="dialog-hint">账号由管理员分发，不开放自助注册。密码建议 16 位以上随机串。</p>
      <div class="field"><label>用户名（登录名）</label><el-input v-model="createForm.username" placeholder="字母数字下划线，2~64 位" /></div>
      <div class="field"><label>显示名</label><el-input v-model="createForm.displayName" placeholder="如：张三" /></div>
      <div class="field"><label>角色</label>
        <el-select v-model="createForm.role" style="width:100%">
          <el-option label="用户（只管自己的报告）" value="user" />
          <el-option label="管理员（可管全部）" value="admin" />
        </el-select>
      </div>
      <div class="field"><label>初始口令</label><el-input v-model="createForm.password" type="password" show-password placeholder="至少 8 位，由管理员单独分发" /></div>
      <template #footer>
        <button class="btn" @click="createVisible = false">取消</button>
        <button class="btn btn-solid" @click="submitCreate">创建</button>
      </template>
    </el-dialog>

    <!-- 法条详情弹层 -->
    <el-dialog v-model="normDetailVisible" width="min(640px, 94vw)" class="admin-dialog norm-dialog">
      <template #header>
        <div class="norm-dialog-head">
          <span class="norm-dialog-no num">{{ normDetail?.short }} {{ normDetail?.no }}</span>
          <span class="norm-dialog-law">{{ normDetail?.law }}</span>
        </div>
      </template>
      <div v-if="normDetail" class="norm-detail">
        <div class="norm-detail-meta">
          <span class="chip">{{ normDetail.status || '生效' }}</span>
          <span class="hint">生效日 {{ normDetail.effective_from || '—' }}</span>
          <span v-for="t in normDetail.tags" :key="t" class="tag-mini">{{ t }}</span>
        </div>
        <div class="norm-detail-text">{{ normDetail.text }}</div>
      </div>
      <template #footer>
        <button class="btn" @click="normDetailVisible = false">关闭</button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
/* 与 admin-design/index.html 同一套 token 与版式，样式详见该设计稿注释 */
.shell { max-width: var(--shell-w); width: 100%; margin: 0 auto; padding: var(--sp-5) var(--sp-5) var(--sp-3); }
.admin-title { display: flex; align-items: baseline; gap: var(--sp-3); padding-bottom: var(--sp-3); border-bottom: 1px solid var(--rule); margin-bottom: var(--sp-4); }
.admin-title b { font-size: var(--fs-lg); font-weight: 600; }
.admin-title span { font-size: var(--fs-xs); color: var(--ink-3); }
.grid { display: grid; grid-template-columns: 168px minmax(0, 1fr); gap: var(--sp-5); align-items: start; }
.side { position: sticky; top: 76px; }
.side-title { font-size: var(--fs-xs); color: var(--ink-3); letter-spacing: .08em; padding: 0 var(--sp-3) var(--sp-2); }
.side button { display: flex; align-items: baseline; gap: var(--sp-2); width: 100%; text-align: left; border: 0; border-left: 2px solid transparent; background: transparent; padding: 6px var(--sp-3); font-size: var(--fs-sm); color: var(--ink-3); cursor: pointer; }
.side button:hover { background: var(--wash); color: var(--ink); }
.side button.active { border-left-color: var(--ink); background: var(--wash); color: var(--ink); font-weight: 600; }
.side .idx { font-family: var(--font-mono); font-size: var(--fs-xs); color: var(--ink-4); width: 14px; flex: none; }
.side button.active .idx { color: var(--ink-2); }
.side-note { margin: var(--sp-5) var(--sp-3) 0; padding-top: var(--sp-3); border-top: 1px solid var(--rule); font-size: var(--fs-xs); line-height: 1.8; color: var(--ink-3); }
.panel { background: var(--surface); border: 1px solid var(--rule); border-radius: var(--r-2); }
.panel-head { display: flex; align-items: center; gap: var(--sp-3); flex-wrap: wrap; padding: var(--sp-3) var(--sp-4); border-bottom: 1px solid var(--rule); }
.panel-head b { font-size: var(--fs-lg); font-weight: 600; }
.tools { margin-left: auto; display: flex; gap: var(--sp-2); }
.panel-body { padding: var(--sp-4); }
.note { display: flex; gap: var(--sp-3); background: var(--wash); border-left: 3px solid var(--ink); border-radius: var(--r-2); padding: var(--sp-3) var(--sp-4); font-size: var(--fs-sm); line-height: 1.8; color: var(--ink-2); }
.mt { margin-top: var(--sp-3); }
.mb { margin-bottom: var(--sp-4); }
.table-wrap { overflow-x: auto; border: 1px solid var(--rule); border-radius: var(--r-2); }
table { width: 100%; border-collapse: collapse; font-size: var(--fs-sm); }
th { background: var(--wash); text-align: left; font-weight: 600; letter-spacing: .02em; padding: 7px var(--sp-3); border-bottom: 1px solid var(--rule); white-space: nowrap; }
td { padding: 8px var(--sp-3); border-bottom: 1px solid var(--rule); vertical-align: middle; }
tbody tr:last-child td { border-bottom: 0; }
tbody tr:hover td { background: var(--wash); }
.actions { display: flex; gap: var(--sp-2); align-items: center; white-space: nowrap; }
.actions .sep { width: 1px; height: 12px; background: var(--rule); flex: none; }
.filters { display: flex; gap: var(--sp-3); align-items: center; flex-wrap: wrap; margin-bottom: var(--sp-3); }
.filters label { font-size: var(--fs-xs); color: var(--ink-3); }
.filters select, .filters input { font: inherit; font-size: var(--fs-xs); padding: 3px 8px; height: 28px; border: 1px solid var(--ink-4); border-radius: var(--r-2); background: var(--surface); min-width: 110px; }
.filters input { min-width: 190px; }
.kpis { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: var(--sp-3); margin-bottom: var(--sp-4); }
.kpi { border: 1px solid var(--rule); border-radius: var(--r-2); padding: var(--sp-3) var(--sp-4); background: var(--surface); }
.kpi .k { font-size: var(--fs-xs); color: var(--ink-3); }
.kpi .v { font-size: var(--fs-xl); font-weight: 600; line-height: 1.4; margin-top: 2px; }
.kpi .s { font-size: var(--fs-xs); color: var(--ink-3); }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: var(--sp-4); }
h4 { font-size: var(--fs-base); font-weight: 600; margin: var(--sp-2) 0 var(--sp-3); padding-bottom: var(--sp-2); border-bottom: 1px solid var(--rule); }
.subhead { margin-top: 0; display: flex; align-items: baseline; gap: var(--sp-2); }
.subhead.mt-lg { margin-top: var(--sp-5); }
.subcount { font-size: var(--fs-xs); color: var(--ink-3); font-weight: 400; }
.bar-row { display: grid; grid-template-columns: 76px 1fr 68px; align-items: center; gap: var(--sp-3); margin-bottom: var(--sp-2); font-size: var(--fs-xs); }
.bar-row .bar { height: 10px; background: var(--wash); border: 1px solid var(--rule); border-radius: var(--r-1); overflow: hidden; }
.bar-row .bar i { display: block; height: 100%; background: var(--ink); font-style: normal; }
.bar-row .bar i.soft { background: var(--ink-4); }
.bar-row .val { text-align: right; color: var(--ink-2); }
.spark { display: flex; align-items: flex-end; gap: 6px; height: 88px; border-bottom: 1px solid var(--rule); margin-top: var(--sp-2); }
.spark div { flex: 1; background: var(--ink); border-radius: var(--r-1) var(--r-1) 0 0; min-height: 2px; }
.spark-labels { display: flex; gap: 6px; margin-top: var(--sp-1); font-size: var(--fs-xs); color: var(--ink-3); }
.spark-labels span { flex: 1; text-align: center; }
.progress { height: 10px; background: var(--wash); border: 1px solid var(--rule); border-radius: var(--r-1); overflow: hidden; margin: var(--sp-2) 0; }
.chip { display: inline-block; font-size: var(--fs-xs); line-height: 18px; padding: 0 5px; border: 1px solid var(--rule-strong); border-radius: var(--r-1); background: var(--surface); color: var(--ink); }
.num { font-family: var(--font-mono); font-variant-numeric: tabular-nums; }
.hint { color: var(--ink-3); font-size: var(--fs-xs); }
.clamp { display: block; max-width: 340px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.tag-mini { display: inline-block; font-size: var(--fs-xs); line-height: 17px; padding: 0 4px; margin: 0 3px 2px 0; border: 1px solid var(--rule); border-radius: var(--r-1); background: var(--wash); color: var(--ink-2); }
.field { margin-bottom: var(--sp-3); }
.field label { display: block; font-size: var(--fs-xs); color: var(--ink-3); margin-bottom: var(--sp-1); }
.dialog-hint { margin: 0 0 var(--sp-3); font-size: var(--fs-xs); color: var(--ink-3); line-height: 1.6; }
.fb-card { border: 1px solid var(--rule); border-radius: var(--r-2); padding: var(--sp-3); margin-bottom: var(--sp-2); }
.fb-head { display: flex; align-items: center; gap: var(--sp-3); flex-wrap: wrap; }
.fb-text { margin: var(--sp-2) 0; font-size: var(--fs-sm); line-height: 1.7; }
.fb-reply { margin: var(--sp-2) 0; padding: var(--sp-2); background: var(--wash); border-left: 2px solid var(--ink); font-size: var(--fs-sm); }
.fb-actions { display: flex; gap: var(--sp-2); }
/* 法宝管理 */
.quota-cloud { display: flex; align-items: center; gap: var(--sp-2); flex-wrap: wrap; margin-bottom: var(--sp-3); }
.qchip {
  display: inline-flex; align-items: center; gap: 6px;
  padding: 3px 8px; border: 1px solid var(--rule); border-radius: var(--r-2);
  font-size: var(--fs-xs); background: var(--wash);
}
.mini {
  font: inherit; font-size: var(--fs-xs); line-height: 18px; padding: 0 6px;
  cursor: pointer; background: transparent; color: var(--ink-2);
  border: 1px solid var(--rule-strong); border-radius: var(--r-1);
}
.mini:hover { border-color: var(--cinnabar); color: var(--cinnabar); }
.agent-cell {
  max-width: 420px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  font-size: var(--fs-sm);
}
/* 用户已删除的对话：整行淡化 + 内容划横线，一眼区分"还在用"和"用户删了" */
tr.is-deleted > td { opacity: .55; }
.agent-cell.strike { text-decoration: line-through; text-decoration-thickness: 1px; }
.del-tag {
  margin-left: 4px;
  color: var(--cinnabar);
  border-color: var(--cinnabar);
}
/* 可点击的行：给个手型，表示"点我开全文" */
tr.clickable { cursor: pointer; }
tr.clickable:hover > td { background: var(--wash); }
/* 对话全文弹窗 */
.detail-meta { display: flex; align-items: center; gap: var(--sp-3); margin-bottom: var(--sp-3); font-size: var(--fs-xs); color: var(--ink-3); }
.detail-block { margin-bottom: var(--sp-3); }
.detail-label {
  font-size: var(--fs-xs); color: var(--ink-3); margin-bottom: 4px;
  letter-spacing: .04em;
}
.detail-body {
  padding: var(--sp-3); border: 1px solid var(--rule); border-radius: var(--r-2);
  background: var(--wash); font-size: var(--fs-sm); line-height: 1.85;
  white-space: pre-wrap; word-break: break-word;
  max-height: 40vh; overflow-y: auto;
}
/* 按钮：方角、细线、墨色主按钮，与设计稿一致 */
.btn { font: inherit; font-size: var(--fs-xs); line-height: 22px; padding: 2px 10px; border: 1px solid var(--rule-strong); border-radius: var(--r-2); background: var(--surface); color: var(--ink); cursor: pointer; white-space: nowrap; }
.btn:hover { background: var(--wash); border-color: var(--ink-3); }
.btn-solid { background: var(--ink); border-color: var(--ink); color: #fff; }
.btn-danger { color: var(--cinnabar); border-color: transparent; background: transparent; padding: 2px 4px; }
.btn:disabled { color: var(--ink-5); border-color: var(--rule); background: var(--surface); cursor: not-allowed; }
/* 法条库卡片列表：比原表格清爽，整条可点 */
.norm-list { display: grid; gap: var(--sp-2); }
.norm-item {
  display: block; width: 100%; text-align: left; font: inherit; cursor: pointer;
  background: var(--surface); border: 1px solid var(--rule); border-radius: var(--r-2);
  padding: var(--sp-3) var(--sp-4); transition: border-color .15s, background .15s;
}
.norm-item:hover { border-color: var(--ink-3); background: var(--wash); }
.norm-item-head { display: flex; align-items: baseline; gap: var(--sp-3); }
.norm-no { font-size: var(--fs-sm); font-weight: 600; color: var(--ink); white-space: nowrap; }
.norm-law { font-size: var(--fs-xs); color: var(--ink-3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.norm-arrow { margin-left: auto; font-size: var(--fs-md); color: var(--ink-4); }
.norm-text {
  margin: var(--sp-2) 0; font-size: var(--fs-sm); line-height: 1.7; color: var(--ink-2);
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
}
.norm-foot { display: flex; align-items: center; gap: var(--sp-1); flex-wrap: wrap; }
.norm-date { margin-left: auto; font-size: var(--fs-xs); color: var(--ink-4); }
/* 详情弹层 */
.norm-dialog-head { display: flex; align-items: baseline; gap: var(--sp-3); flex-wrap: wrap; }
.norm-dialog-no { font-size: var(--fs-md); font-weight: 600; }
.norm-dialog-law { font-size: var(--fs-xs); color: var(--ink-3); }
.norm-detail-meta { display: flex; align-items: center; gap: var(--sp-2); flex-wrap: wrap; padding-bottom: var(--sp-3); border-bottom: 1px solid var(--rule); }
.norm-detail-text { margin-top: var(--sp-3); font-size: var(--fs-md); line-height: 1.9; color: var(--ink); white-space: pre-wrap; }
@media (max-width: 820px) {
  .grid { grid-template-columns: 1fr; }
  .side { position: static; display: flex; gap: var(--sp-1); flex-wrap: wrap; border-bottom: 1px solid var(--rule); padding-bottom: var(--sp-2); }
  .side-title, .side-note { display: none; }
  .side button { width: auto; border-left: 0; border-bottom: 2px solid transparent; padding: 4px var(--sp-2); }
  .side button.active { border-left: 0; border-bottom-color: var(--ink); background: transparent; }
  .kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .two { grid-template-columns: 1fr; }
}
</style>
