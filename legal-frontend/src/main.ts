import { createPinia } from 'pinia'
import { createApp } from 'vue'

import ElementPlus from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import 'element-plus/dist/index.css'

import App from './App.vue'
import router from './router'
import './style.css'

// 开发期 Element Plus 全量引入 —— 打包体积那点差别不值得多花半天折腾按需引入
const app = createApp(App)
app.use(createPinia())
app.use(router)
app.use(ElementPlus, { locale: zhCn }) // 中文：表格分页、日期、空状态都跟着变
app.mount('#app')
