<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'

const route = useRoute()

const navs = [
  { path: '/consult', label: '法律咨询' },
  { path: '/report', label: '报告详情' },
  { path: '/history', label: '历史记录' },
  { path: '/norms', label: '法条库浏览' },
  { path: '/probe', label: '法条库探针' },
  { path: '/system', label: '系统状态' },
]

/**
 * 用 startsWith 而不是全等：/report/:name? 带报告名时
 * （/report/2026-09-25-xxx）全等匹配不上，导航项会失去选中态。
 */
const active = computed(() => route.path)
function isActive(path: string) {
  return active.value === path || active.value.startsWith(`${path}/`)
}
</script>

<template>
  <el-container class="app">
    <el-header class="app-header">
      <div class="brand">
        <span class="brand-title">校园法律事务助手</span>
        <span class="brand-sub">法条检索 + 结构化分析 · 本地推理</span>
      </div>
      <!-- 用普通 router-link 而不是 el-menu：默认的蓝色下划线是最后一处
           与「卷宗纸本」冲突的元素，而且这里本来也不需要菜单组件的能力 -->
      <nav class="nav">
        <router-link
          v-for="n in navs"
          :key="n.path"
          :to="n.path"
          class="nav-link"
          :class="{ 'is-active': isActive(n.path) }"
        >
          {{ n.label }}
        </router-link>
      </nav>
    </el-header>

    <el-main class="app-main">
      <router-view />
    </el-main>

    <el-footer class="app-footer">
      <!--
        ★ 免责声明**常驻可见，不可折叠**。
          这不是客套 —— 系统的定性判断在全新领域上大概三到五成正确，
          读报告的人必须知道这一点。
          版式上它是一个常驻的尾注带（唯一的整幅淡墨底区块，扫一眼就能看到），
          但**刻意不用黄色告警色**：告警色在这个界面里是留给"这一条别信"的，
          用在一条永远在场的声明上会把告警色本身稀释掉。
      -->
      <div class="foot-note">
        <span class="chip foot-label">免责</span>
        <p class="foot-text">
          本系统基于单方陈述与有限材料自动生成，<b>仅供参考，不构成法律意见</b>，
          亦不替代执业律师的个案审查。系统会拒绝回答法条库未覆盖的问题，
          但回答正确性仍受模型能力限制，请务必核对引用的法条原文。
        </p>
      </div>
    </el-footer>

  </el-container>
</template>

<style scoped>
.app {
  min-height: 100vh;
}
.app-header {
  display: flex;
  align-items: baseline;
  gap: var(--sp-5);
  flex-wrap: wrap;
  border-bottom: 1px solid var(--rule);
  background: var(--surface);
  height: auto;
  padding: var(--sp-3) var(--sp-5);
  /* 顶栏常驻：滚动长报告时导航不用回到顶部去找 */
  position: sticky;
  top: 0;
  z-index: 20;
}
.brand {
  display: flex;
  align-items: baseline;
  gap: var(--sp-3);
  white-space: nowrap;
}
.brand-title {
  font-size: var(--fs-lg);
  font-weight: 600;
  letter-spacing: 0.02em;
}
.brand-sub {
  font-size: var(--fs-xs);
  color: var(--ink-3);
  padding-left: var(--sp-3);
  border-left: 1px solid var(--rule);
}
.nav {
  flex: 1;
  display: flex;
  align-items: baseline;
  gap: var(--sp-5);
  flex-wrap: wrap;
  justify-content: flex-end;
}
.nav-link {
  font-size: var(--fs-sm);
  color: var(--ink-3);
  text-decoration: none;
  padding-bottom: 2px;
  border-bottom: 2px solid transparent;
  transition: color var(--el-transition-duration) ease;
}
.nav-link:hover {
  color: var(--ink);
}
/* 选中态用墨色下划线。**不用朱砂**：朱砂是留给否定与风险的，
   导航选中不是"风险"，借它会削弱那个颜色的含义。 */
.nav-link.is-active {
  color: var(--ink);
  font-weight: 600;
  border-bottom-color: var(--ink);
}
.app-main {
  max-width: var(--shell-w);
  width: 100%;
  margin: 0 auto;
  padding: var(--sp-5) var(--sp-5) var(--sp-2);
}
.app-footer {
  max-width: var(--shell-w);
  width: 100%;
  margin: 0 auto;
  padding: 0 var(--sp-5) var(--sp-5);
  height: auto;
}
.foot-note {
  display: flex;
  align-items: baseline;
  gap: var(--sp-3);
  background: var(--wash);
  border-left: 2px solid var(--ink);
  border-radius: var(--r-2);
  padding: var(--sp-3) var(--sp-4);
}
/* 几何来自共享的 .chip，这里只补它自己的两处差异 */
.foot-label {
  flex: none;
  font-weight: 600;
  letter-spacing: 0.08em;
  background: var(--surface);
}
.foot-text {
  margin: 0;
  font-size: var(--fs-xs);
  line-height: 1.75;
  /* ink-3 对淡墨底折算后仍 ≥4.5:1 —— 免责声明绝不能用浅灰糊过去 */
  color: var(--ink-2);
}
.foot-text b {
  color: var(--ink);
}
/* 窄屏：品牌竖排、导航独占一整行。
   不这么处理的话，`.brand` 的 nowrap 会把顶栏撑到比视口还宽，
   导航被挤成右侧一条竖列（每个链接一行），整页出现横向滚动条。 */
@media (max-width: 720px) {
  .app-header {
    gap: var(--sp-2);
    padding: var(--sp-3) var(--sp-4);
  }
  .brand {
    flex-direction: column;
    align-items: flex-start;
    flex-wrap: wrap;
    white-space: normal;
  }
  .brand-sub {
    border-left: none;
    padding-left: 0;
  }
  .nav {
    flex: 1 1 100%;
    justify-content: flex-start;
    gap: var(--sp-4);
  }
  .app-main,
  .app-footer {
    padding-left: var(--sp-4);
    padding-right: var(--sp-4);
  }
}
</style>
