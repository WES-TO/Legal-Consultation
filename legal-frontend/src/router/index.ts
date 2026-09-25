import { createRouter, createWebHistory } from 'vue-router'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/consult' },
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
  ],
})

router.afterEach((to) => {
  const t = to.meta.title as string | undefined
  document.title = t ? `${t} · 校园法律事务助手` : '校园法律事务助手'
})

export default router
