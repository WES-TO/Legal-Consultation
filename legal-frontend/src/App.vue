<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { whoami, logout } from '@/api/client'
import { useAnalysisStore } from '@/stores/analysis'
import * as auth from '@/api/auth'
import AgentPet from '@/components/AgentPet.vue'
import AgentPanel from '@/components/AgentPanel.vue'
import { ANNOUNCEMENT_VERSION, ANNOUNCEMENT_USER, ANNOUNCEMENT_ADMIN } from '@/content/announcement'

const route = useRoute()
const router = useRouter()
const analysis = useAnalysisStore()
/** 智能体会话抽屉是否打开 */
const agentOpen = ref(false)

/**
 * 更新公告弹窗。
 * ★ 两份内容：管理员看到管理端版（含「法宝管理」章节），其他人看用户端版。
 * ★ 已读按「版本 + 端」分别记录 —— 同一浏览器里管理员看完，换普通账号登录
 *   仍应该看到用户端那份（内容不一样）。
 * ★ 与免责弹窗错开：免责更重要，等它关掉再弹公告，避免两个遮罩叠在一起。
 */
const MarkdownView = defineAsyncComponent(() => import('@/components/MarkdownView.vue'))
const updateOpen = ref(false)
const updateBody = ref('')
/** 用户是否勾选了"本次公告不再弹出"。**只有勾选才记住** —— 默认每次登录都弹。 */
const updateNoMore = ref(false)

function updateSeenKey(): string {
  // ★ 按「具体用户」记，不是按角色记：同一个浏览器上 A 勾了"不再弹出"，
  //   B 登录时必须照样弹 —— 公告是给每个人看的，不是给"这类人"看的。
  //   username 参与 key，天然把每个人分开；再加角色，是因为管理员看到的是
  //   另一份内容（含「法宝管理」），账号角色若被调整也应重新弹一次。
  const u = auth.currentUser.value || 'anon'
  const r = auth.role.value === 'admin' ? 'admin' : 'user'
  // -opt2：旧版按角色记的已读数据作废（那是"点一次就不再弹"的老逻辑）
  return `legal-update-seen-${ANNOUNCEMENT_VERSION}-${u}-${r}-opt2`
}

function maybeShowUpdate() {
  if (!auth.currentUser.value) return          // 未登录不弹
  if (updateOpen.value) return                 // 已经弹着，别重复触发
  try {
    if (localStorage.getItem(updateSeenKey()) === '1') return   // 主动勾选过"不再弹出"
  } catch { /* 隐私模式读不到就当没看过，弹一次也无妨 */ }
  updateNoMore.value = false                   // 每次弹出都从"未勾选"开始
  updateBody.value = auth.role.value === 'admin' ? ANNOUNCEMENT_ADMIN : ANNOUNCEMENT_USER
  updateOpen.value = true
}

function closeUpdate() {
  // ★ 只有勾了"本次公告不再弹出"才写已读记录；不勾就留空，下次登录继续弹。
  if (updateNoMore.value) {
    try { localStorage.setItem(updateSeenKey(), '1') } catch { /* 存不进去下次再弹 */ }
  }
  updateOpen.value = false
}


/**
 * 免责声明正文。**只此一份。**
 *
 * ★ 页脚那条和开屏弹窗用的必须是同一个字符串：两处各写一遍的话，
 *   改了这处忘那处，就会出现"弹窗说的和页脚写的不是一回事" ——
 *   而在免责声明上，这种不一致本身就是风险。
 * ★ 之所以开屏就要弹一次，而不是只放在页脚：页脚是**永远在场**的东西，
 *   人扫两眼就当背景了；而"不构成法律意见"这件事，是要在**开始用之前**
 *   让人过一遍的。页脚负责常驻提醒，弹窗负责确保第一次一定看到。
 */
const DISCLAIMER =
  '本系统基于单方陈述与有限材料自动生成，仅供参考，不构成法律意见，' +
  '亦不替代执业律师的个案审查。系统会拒绝回答法条库未覆盖的问题，' +
  '但回答正确性仍受模型能力限制，请务必核对引用的法条原文。'

/** 开屏免责弹窗是否可见。默认 true —— 每次打开页面都要过一遍。 */
const noticeOpen = ref(true)

// 免责关掉之后再考虑公告（两个遮罩不能叠在一起）
watch(noticeOpen, (v) => { if (!v) maybeShowUpdate() })

/**
 * ★ 登录成功后也要考虑公告。
 *   之前的错：只在"关掉免责声明"那一刻检查一次 —— 而用户往往是先关免责、
 *   再去登录，等登录成功时那次检查早就过了且当时还没身份，于是公告永远不弹。
 *   这里盯住身份从空变成有值的瞬间补一次。
 */
watch(() => auth.currentUser.value, (u) => {
  if (u && !noticeOpen.value) maybeShowUpdate()
})

const navs = [
  { path: '/consult', label: '法律咨询' },
  { path: '/report', label: '报告详情' },
  { path: '/history', label: '历史记录' },
  { path: '/favorites', label: '我的收藏' },
  { path: '/feedback', label: '意见反馈' },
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
/** 登录页自成一体，不套顶栏/页脚外壳 */
const isLoginPage = computed(() => route.path === '/login')

// ─────────────── 访问口令 ───────────────
//
// ★ 解锁 UI 做成**这里的全局对话框，不加路由守卫**。
//   守卫的思路是"拦在路由上"，但它拦不住最要紧的那一条：
//   用户本来就停在 /consult，直接点"开始分析" —— 没有路由切换，守卫不会触发。
//   而"哪个请求会先撞上 401"是无法预知的（历史页挂在 onMounted 上、探针页要手点）。
//   所以口令这层唯一的可靠落点是**请求本身**：三处 fetch 都会带口令头，
//   401 一律走 auth.onUnauthorized()，它负责弹这个框。

const draft = ref('')
const busy = ref(false)
const unlockError = ref('')

/**
 * el-dialog 的 v-model 不能直接绑 `auth.unlockVisible`：编译出来是给一个
 * **模块命名空间**上的属性赋值，而 ES 模块的命名空间是只读的。
 * 包一层可写的 computed —— 读写的仍是 auth 里那一份，不存在第二份真相。
 */
const unlockOpen = computed({
  get: () => auth.unlockVisible.value,
  set: (v: boolean) => {
    auth.unlockVisible.value = v
  },
})
/** 闸门是否开着（null = 还没探到）。用 computed 是为了让模板里读到的是值不是 ref */
const gateOn = computed(() => auth.gateOn.value)
const me = computed(() => auth.currentUser.value)

/**
 * 启动探测。三种结果分开处置，**不能合并**：
 *   · 200 authenticated —— 口令有效，记下身份；
 *   · 200 未认证 —— 闸门关着，什么都不做（不要弹框！）；
 *   · 401 / 网络错误 —— 前者已经在 onUnauthorized 里弹了解锁框，
 *     后者（后端没起来）**刻意不弹**：口令错和"服务没起"必须分得开，
 *     否则用户会对着一个永远输不对的框反复试。
 */
onMounted(async () => {
  try {
    const me = await whoami()
    auth.currentUser.value = me.user
    auth.gateOn.value = me.authenticated
    if (me.dbUser) {
      auth.dbMode.value = true
      auth.role.value = me.role || ''
      auth.displayName.value = me.displayName || me.user
    }
  } catch {
    /* 401 已由 onUnauthorized 处理（数据库模式跳登录页）；网关没通留给系统状态页 */
  } finally {
    // 探测结束必须放行路由守卫，否则会卡在守卫里
    auth.markBootstrapped()
    // ★ 兜底：用户可能在 whoami 返回之前就把免责弹窗关掉了，
    //   那时 maybeShowUpdate 因为拿不到身份而提前返回。这里补一次。
    if (!noticeOpen.value) maybeShowUpdate()
  }
})

function openUnlock() {
  unlockError.value = ''
  auth.unlockVisible.value = true
}

/** 退出：数据库模式走 logout + 回登录页；旧口令模式沿用它自己的清法 */
async function lock() {
  // ★ 先清分析态：上一个用户没手动清的问题/结论不能留给下一个登录的人
  analysis.clearAll()
  if (auth.dbMode.value === true) {
    await logout()
    auth.clearIdentity()
    router.push('/login')
    return
  }
  auth.unlockSuppressed.value = true
  auth.clearPass()
  auth.currentUser.value = ''
  auth.unlockSeq.value += 1
}

/**
 * 验证并保存口令。
 *
 * ⚠️ **先存再验，验失败再回滚**（而不是验完再存）：`whoami()` 走的是同一套
 *   `authHeaders()`，口令不先进 state 的话，这次验证请求根本没带口令、
 *   必然是 401 —— 那会变成一个"永远提示口令错"的死循环。
 */
async function submitUnlock() {
  const v = draft.value.trim()
  if (!v || busy.value) return
  busy.value = true
  unlockError.value = ''
  const prev = auth.passphrase.value
  auth.setPass(v)
  try {
    const me = await whoami()
    auth.currentUser.value = me.user
    auth.gateOn.value = true
    auth.unlockVisible.value = false
    draft.value = ''
    // 通知各页面重取数据（它们可能刚因为 401 显示成空列表）
    auth.unlockSeq.value += 1
  } catch (e) {
    auth.setPass(prev) // 错的不要留下，也别把原来那条好的冲掉
    unlockError.value = e instanceof Error ? e.message : String(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <el-container class="app">
    <el-header v-if="!isLoginPage" class="app-header">
      <div class="brand">
        <span class="brand-title">乐宇法宝</span>
        <span class="brand-sub">法条检索 + 结构化分析 · 本地推理</span>
      </div>
      <!-- 用普通 router-link 而不是 el-menu：默认的蓝色下划线是最后一处
           与「卷宗纸本」冲突的元素，而且这里本来也不需要菜单组件的能力 -->
      <nav class="nav">
        <!-- 「法宝」：智能体入口，放在最左侧（法律咨询之前）。不是路由，点它拉开抽屉。 -->
        <button
          v-if="!!me"
          type="button"
          class="nav-link nav-agent"
          :class="{ 'is-active': agentOpen }"
          title="法宝 · 法律智能助手"
          @click="agentOpen = true"
        >法宝</button>
        <router-link
          v-for="n in navs"
          :key="n.path"
          :to="n.path"
          class="nav-link"
          :class="{ 'is-active': isActive(n.path) }"
        >
          {{ n.label }}
        </router-link>
        <!-- 管理端入口：仅数据库管理员可见（后端 /admin/** 再验一次角色） -->
        <router-link
          v-if="auth.role.value === 'admin'"
          to="/admin"
          class="nav-link"
          :class="{ 'is-active': isActive('/admin') }"
        >管理</router-link>
        <!-- 身份指示：数据库模式显示"已解锁 · 显示名"，点它换账号（回登录页）；
             旧口令模式点它弹解锁框。 -->
        <button
          v-if="gateOn"
          type="button"
          class="who"
          :class="{ 'is-locked': !me }"
          :title="me ? '点这里切换账号' : '点这里登录'"
          @click="auth.dbMode.value === true ? router.push('/login') : openUnlock()"
        >
          <span class="who-dot" aria-hidden="true"></span>
          {{ me ? `已解锁 · ${auth.displayName.value || me}` : '未解锁' }}
        </button>
        <!-- 退出：数据库模式清 token 并清空屏幕上的记录，防止下一个人接手看到 -->
        <button v-if="gateOn && me" type="button" class="who who-lock" title="退出登录" @click="lock">
          退出
        </button>
      </nav>
    </el-header>

    <el-main :class="isLoginPage ? 'app-main-login' : 'app-main'">
      <router-view />
    </el-main>

    <!-- 法律智能体：桌宠 + 侧边会话。登录后才显示（未登录没有身份，接口会 401）。 -->
    <template v-if="!isLoginPage && !!me">
      <AgentPet @open="agentOpen = true" />
      <AgentPanel v-model="agentOpen" />
    </template>

    <el-footer v-if="!isLoginPage" class="app-footer">
      <!--
        ★ 免责声明**常驻可见，不可折叠**。
          这不是客套 —— 系统的定性判断在全新领域上大概三到五成正确，
          读报告的人必须知道这一点。
          版式上它是一个常驻的尾注带（唯一的整幅淡墨底区块，扫一眼就能看到），
          但**刻意不用黄色告警色**：告警色在这个界面里是留给"这一条别信"的，
          用在一条永远在场的声明上会把告警色本身稀释掉。
        ⚠️ 正文取自 `DISCLAIMER`（脚本区那一个常量），**不要在这里再写一遍** ——
          它和开屏弹窗必须是同一句话，各写一份必然漂移。
      -->
      <div class="foot-note">
        <span class="chip foot-label">免责</span>
        <p class="foot-text">{{ DISCLAIMER }}</p>
      </div>
    </el-footer>

    <!-- ─────────── 开屏免责声明（每次打开都要过） ─────────── -->
    <el-dialog
      v-model="noticeOpen"
      title="免责声明"
      width="min(560px, 92vw)"
      align-center
      :close-on-click-modal="false"
      :close-on-press-escape="false"
      :show-close="false"
      append-to-body
    >
      <p class="notice-text">{{ DISCLAIMER }}</p>
      <!-- ★ 不是每条都等重：真正要人记住的是「不构成法律意见」和
           「务必核对法条原文」这两句，所以把它们拎出来单列。
           提醒的有效性取决于**说几件事**，而不是**说得多大声**。 -->
      <ul class="notice-list">
        <li>它是<strong>参考</strong>，不是法律意见，也不能替代律师的个案审查。</li>
        <!-- ⚠️ 这里**不能**写"库外问题会被拒答" —— 那是内部说法，用户看不懂，
             而且第一反应是"我问的每个新问题都会被拒吗"。判断依据是
             **库里有没有对应法条**，不是问题新不新，这句必须把这个说清楚。 -->
        <li>
          <b>只回答法条库收录范围内的问题</b>：库里没有对应法条的（如商标、专利、公司股权）
          会被直接拒答，
        </li>
        <li>库内问题的<b>正确性仍受模型能力限制</b> —— 引用法条请核对原文。</li>
        <li>
          库里收了哪些，可在「法条库浏览」页查看；拿不准能不能答，
          先用「法条库探针」试一下（<b>不调模型、秒回、免费</b>）。
        </li>
      </ul>
      <template #footer>
        <el-button type="primary" @click="noticeOpen = false">我已阅读并知悉</el-button>
      </template>
    </el-dialog>

    <!-- ─────────── 更新公告（版本变了才弹一次；两端内容不同） ─────────── -->
    <el-dialog
      v-model="updateOpen"
      :title="`乐宇法宝 ${ANNOUNCEMENT_VERSION} 更新公告`"
      width="min(680px, 94vw)"
      align-center
      :close-on-click-modal="false"
      append-to-body
      class="update-dialog"
    >
      <div class="update-body">
        <MarkdownView :source="updateBody" />
      </div>
      <template #footer>
        <div class="update-foot">
          <el-checkbox v-model="updateNoMore" class="no-more">本次公告不再弹出</el-checkbox>
          <el-button type="primary" @click="closeUpdate">我知道了</el-button>
        </div>
      </template>
    </el-dialog>

    <!-- ─────────── 解锁（全局，唯一的入口） ─────────── -->
    <el-dialog
      v-model="unlockOpen"
      :title="me ? '切换访问口令' : '输入访问口令'"
      width="min(440px, 92vw)"
      align-center
      :close-on-click-modal="false"
      append-to-body
    >
      <p class="unlock-hint">
        本系统的报告<b>按人隔离</b>，需要口令才能查看与分析。口令由管理员分发，
        不会上传到任何地方 —— 它只随请求发给本机的网关。
      </p>
      <el-input
        v-model="draft"
        type="password"
        show-password
        placeholder="访问口令"
        autocomplete="off"
        aria-label="访问口令"
        @keyup.enter="submitUnlock"
      />
      <p v-if="unlockError" class="unlock-err">{{ unlockError }}</p>
      <template #footer>
        <el-button @click="unlockOpen = false">稍后</el-button>
        <el-button type="primary" :loading="busy" @click="submitUnlock">解锁</el-button>
      </template>
    </el-dialog>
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
/* 「法宝」是个按钮不是链接：清掉按钮默认外观，用朱砂圆点做标识，
   让人一眼看出它和旁边的页面导航"不是一类东西"。 */
.nav-agent {
  font: inherit;
  font-size: var(--fs-sm);
  background: transparent;
  border: none;
  border-bottom: 2px solid transparent;
  cursor: pointer;
  color: var(--ink-3);
  padding: 0 0 2px;
  position: relative;
}
.nav-agent::before {
  content: '';
  display: inline-block;
  width: 6px; height: 6px; border-radius: 50%;
  background: var(--cinnabar);
  margin-right: 5px;
  vertical-align: 2px;
}
.nav-agent:hover { color: var(--cinnabar); }
.nav-agent.is-active { color: var(--cinnabar); border-bottom-color: var(--cinnabar); }
/* 身份指示。刻意做成**按钮**（可点开解锁框），但长得像状态而非操作 ——
   用文字色和一个小圆点区分两态，不用颜色功能色：
   朱砂在这里会被读成"出错了"，而"还没解锁"不是错误，是流程的起点。 */
.who {
  font: inherit;
  font-size: var(--fs-xs);
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 1px 8px;
  border: 1px solid var(--rule);
  border-radius: var(--r-1);
  background: var(--surface);
  color: var(--ink-2);
  cursor: pointer;
  transition:
    border-color var(--el-transition-duration) ease,
    color var(--el-transition-duration) ease;
}
.who:hover {
  color: var(--ink);
  border-color: var(--rule-strong);
  background: var(--wash);
}
.who-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--ink);
}
/* 未解锁：空心点（与要件三态的「存疑」同一种视觉语言 —— 未定，不是否定） */
.who.is-locked .who-dot {
  background: transparent;
  box-shadow: inset 0 0 0 1.5px var(--ink-3);
}
.who.is-locked {
  color: var(--ink-3);
}
.app-main {
  max-width: var(--shell-w);
  width: 100%;
  margin: 0 auto;
  padding: var(--sp-5) var(--sp-5) var(--sp-2);
}
/* 登录页自己铺满居中，不套外壳宽度与内边距 */
.app-main-login { width: 100%; padding: 0; }
/* 退出按钮：虚线边，与"切换账号"的圆点按钮区分 */
.who-lock { border-style: dashed; }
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
  /* 底色调深一档、左侧竖线加粗到 3px：**醒目靠加重本身，不靠换颜色**。
     告警色在这个界面里是留给"这一条别信"的，用在一条永远在场的声明上，
     会把那个颜色本身稀释掉 —— 于是下次真有风险时它就不好使了。 */
  background: var(--wash);
  border-left: 3px solid var(--ink);
  border-radius: var(--r-2);
  padding: var(--sp-4);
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
  /* xs → sm：免责声明是全站唯一一处"读不清就等于没写"的文字 */
  font-size: var(--fs-sm);
  line-height: 1.8;
  color: var(--ink);
}
/* 开屏弹窗里的正文。比页脚再大一档 —— 这一次是要人**读**，不是扫 */
.notice-text {
  margin: 0 0 var(--sp-3);
  font-size: var(--fs-md);
  line-height: 1.85;
  color: var(--ink);
}
.notice-list {
  margin: 0;
  padding-left: 20px;
  font-size: var(--fs-sm);
  line-height: 1.9;
  color: var(--ink-2);
}
.notice-list li {
  margin-bottom: 2px;
}
.notice-list strong,
.notice-list b {
  color: var(--ink);
}
/* 对话框里的两段。scoped 属性跟着模板元素走，所以 append-to-body 之后照样命中 */
.unlock-hint {
  margin: 0 0 var(--sp-3);
  font-size: var(--fs-xs);
  line-height: 1.75;
  color: var(--ink-2);
}
.unlock-hint b {
  color: var(--ink);
}
.unlock-err {
  margin: var(--sp-2) 0 0;
  font-size: var(--fs-xs);
  color: var(--cinnabar);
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
/* 更新公告正文：限高滚动，表格不被挤窄 */
.update-body {
  max-height: 62vh;
  overflow-y: auto;
  padding-right: 4px;
}
/* 底栏：勾选框靠左、"我知道了"靠右 */
.update-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
}
.update-foot .no-more { font-size: var(--fs-xs); color: var(--ink-3); }
.update-body :deep(h1) { display: none; }        /* 弹窗标题已有，避免重复 */
.update-body :deep(h2) {
  font-size: var(--fs-md);
  margin: 18px 0 8px;
  padding-bottom: 4px;
  border-bottom: 1px solid var(--rule);
}
.update-body :deep(h2:first-of-type) { margin-top: 4px; }
.update-body :deep(p),
.update-body :deep(li) { font-size: var(--fs-sm); line-height: 1.85; }
.update-body :deep(table) { width: 100%; border-collapse: collapse; margin: 8px 0; font-size: var(--fs-xs); }
.update-body :deep(th),
.update-body :deep(td) { border: 1px solid var(--rule); padding: 6px 8px; text-align: left; vertical-align: top; }
.update-body :deep(th) { background: var(--wash); font-weight: 600; }
.update-body :deep(blockquote) {
  margin: 8px 0; padding: 6px 12px; border-left: 3px solid var(--rule-strong);
  color: var(--ink-3); font-size: var(--fs-xs); background: var(--wash);
}
.update-body :deep(hr) { border: none; border-top: 1px solid var(--rule); margin: 14px 0; }
</style>
