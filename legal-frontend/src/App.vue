<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'

const route = useRoute()
const active = computed(() => route.path)

const navs = [
  { path: '/consult', label: '法律咨询' },
  { path: '/report', label: '报告详情' },
  { path: '/history', label: '历史记录' },
  { path: '/norms', label: '法条库浏览' },
  { path: '/probe', label: '法条库探针' },
  { path: '/system', label: '系统状态' },
]
</script>

<template>
  <el-container class="app">
    <el-header class="app-header">
      <div class="brand">
        <span class="brand-title">校园法律事务助手</span>
        <span class="brand-sub">法条检索 + 结构化分析 · 本地推理</span>
      </div>
      <el-menu :default-active="active" mode="horizontal" router :ellipsis="false" class="nav">
        <el-menu-item v-for="n in navs" :key="n.path" :index="n.path">{{ n.label }}</el-menu-item>
      </el-menu>
    </el-header>

    <el-main class="app-main">
      <router-view />
    </el-main>

    <el-footer class="app-footer">
      <!--
        ★ 免责声明**常驻可见，不可折叠**。
          这不是客套 —— 系统的定性判断在全新领域上大概三到五成正确，
          读报告的人必须知道这一点。
      -->
      <el-alert type="warning" :closable="false" show-icon>
        <template #title>
          本系统基于单方陈述与有限材料自动生成，<b>仅供参考，不构成法律意见</b>，
          亦不替代执业律师的个案审查。系统会拒绝回答法条库未覆盖的问题，
          但回答正确性仍受模型能力限制，请务必核对引用的法条原文。
        </template>
      </el-alert>
    </el-footer>
  </el-container>
</template>

<style scoped>
.app {
  min-height: 100vh;
}
.app-header {
  display: flex;
  align-items: center;
  gap: 32px;
  border-bottom: 1px solid var(--el-border-color-light);
  background: var(--el-bg-color);
}
.brand {
  display: flex;
  flex-direction: column;
  line-height: 1.25;
  white-space: nowrap;
}
.brand-title {
  font-size: 17px;
  font-weight: 600;
}
.brand-sub {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.nav {
  flex: 1;
  border-bottom: none;
}
.app-main {
  max-width: 1180px;
  width: 100%;
  margin: 0 auto;
  padding: 20px 24px 8px;
}
.app-footer {
  max-width: 1180px;
  width: 100%;
  margin: 0 auto;
  padding: 0 24px 20px;
  height: auto;
}
</style>
