import { createPinia } from 'pinia'
import { createApp } from 'vue'

import ElementPlus from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import 'element-plus/dist/index.css'

import App from './App.vue'
import router from './router'
// ⚠️ 顺序有意义，别调换：style.css 必须在 element-plus/dist/index.css **之后**，
//    它靠后加载才能覆盖 Element 的变量和组件样式（同为 :root/同优先级，后者胜）。
import './style.css'

// 开发期 Element Plus 全量引入 —— 打包体积那点差别不值得多花半天折腾按需引入
const app = createApp(App)
app.use(createPinia())

/*
 * ★ dev-only 假数据：URL 带 ?demo=1 时注入一份样例分析结果，并把 /api 请求垫掉，
 *   这样**后端没起来也能看到有数据的完整界面**（做版式和视觉回归要用）。
 *
 *   必须在这里、mount 之前装 —— 各页面是在 onMounted 里发请求的，
 *   晚一个微任务就来不及垫了。
 *
 *   生产构建时 import.meta.env.DEV 为 false，整个分支连动态导入一起被摇掉，
 *   src/dev/demo.ts 不会进入产物。
 */
if (import.meta.env.DEV && new URLSearchParams(location.search).has('demo')) {
  const { installDemo } = await import('./dev/demo')
  installDemo()
}

app.use(router)
app.use(ElementPlus, { locale: zhCn }) // 中文：表格分页、日期、空状态都跟着变
app.mount('#app')
