import { fileURLToPath, URL } from 'node:url'

import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    port: 5173,
    proxy: {
      // ★ 只改这一行就能切换后端。
      //   默认走 Java 网关（8080）—— 网关已验证通过，见 legal-backend/README.md
      //   「验证结果（2026-09-25 实测）」：SSE 逐条到达、422 不被吞、
      //   Python 停掉时快速降级为 ANALYSIS_SERVICE_DOWN。
      //
      //   需要绕过网关直连 Python 分析服务（8000）时：
      //     set VITE_API_TARGET=http://127.0.0.1:8000 && npm run dev
      '/api': {
        target: process.env.VITE_API_TARGET ?? 'http://127.0.0.1:8080',
        changeOrigin: true,
      },
    },
  },
})
