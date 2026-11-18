import { createRouter, createWebHistory } from 'vue-router'
import { token, passphrase, gateOn, role, whenBootstrapped } from '@/api/auth'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/consult' },
    {
      path: '/login',
      name: 'login',
      component: () => import('@/views/LoginView.vue'),
      meta: { title: '登录', public: true },
    },
    {
      path: '/consult',
      name: 'consult',
      component: () => import('@/views/ConsultView.vue'),
      meta: { title: '法律咨询' },
    },
    {
      path: '/norms',
      name: 'norms',
      component: () => import('@/views/NormsView.vue'),
      meta: { title: '法条库浏览' },
    },
    {
      path: '/probe',
      name: 'probe',
      component: () => import('@/views/ProbeView.vue'),
      meta: { title: '法条库探针' },
    },
    {
      // :name 可选 —— 带名字看的是历史存档（可分享、可刷新），
      // 不带名字看的是**当前会话刚跑出来的**那份（还在 Pinia store 里）
      path: '/report/:name?',
      name: 'report',
      component: () => import('@/views/ReportView.vue'),
      meta: { title: '报告详情' },
    },
    {
      path: '/history',
      name: 'history',
      component: () => import('@/views/HistoryView.vue'),
      meta: { title: '历史记录' },
    },
    {
      path: '/system',
      name: 'system',
      component: () => import('@/views/SystemView.vue'),
      meta: { title: '系统状态' },
    },
    {
      path: '/favorites',
      name: 'favorites',
      component: () => import('@/views/FavoritesView.vue'),
      meta: { title: '我的收藏' },
    },
    {
      path: '/feedback',
      name: 'feedback',
      component: () => import('@/views/FeedbackView.vue'),
      meta: { title: '意见反馈' },
    },
    {
      path: '/admin',
      name: 'admin',
      component: () => import('@/views/AdminView.vue'),
      meta: { title: '管理端', requiresAdmin: true },
    },
  ],
})

/**
 * 守卫：等启动探测完成后判断。
 * 闸门关着 / 有身份 → 放行；管理端再按 role 挡一道（后端 /admin/** 还会验一次）。
 */
router.beforeEach(async (to) => {
  if (to.meta.public) return true
  await whenBootstrapped()
  const authed = !!token.value || !!passphrase.value
  if (gateOn.value === false || authed) {
    if (to.meta.requiresAdmin && role.value !== 'admin') return { path: '/consult' }
    return true
  }
  return { path: '/login', query: { redirect: to.fullPath } }
})

router.afterEach((to) => {
  const t = to.meta.title as string | undefined
  document.title = t ? `${t} · 乐宇法宝` : '乐宇法宝'
})

export default router
