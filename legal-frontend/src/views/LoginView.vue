<script setup lang="ts">
/** 独立登录页：用户名 + 密码；比赛时可选"体验"直达用户端/管理端。 */
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { login, demoLogin, demoAvailable } from '@/api/client'
import { setToken, currentUser, role, displayName, dbMode, gateOn, unlockSeq } from '@/api/auth'
import { useAnalysisStore } from '@/stores/analysis'

const route = useRoute()
const router = useRouter()

const username = ref('')
const password = ref('')
const busy = ref(false)
const err = ref('')
const demoOn = ref(false)
const demoBusy = ref('')
/** 密钥输入框 */
const keyVisible = ref(false)
const judgeKey = ref('')
const keyErr = ref('')
const pendingRole = ref<'admin' | 'user'>('user')

onMounted(async () => {
  demoOn.value = await demoAvailable()
})

/** 登录成功后统一设置身份并跳转 */
function applyLogin(data: { token: string; user: string; displayName: string; role: string }, target?: string) {
  // ★ 换账号必清：无论上一个用户是正常退出、token 过期被踢、还是直接关页面重开，
  //   新账号拿到的都必须是干净的分析态，不能看到别人的问题与结论。
  useAnalysisStore().clearAll()
  setToken(data.token)
  currentUser.value = data.user
  role.value = data.role
  displayName.value = data.displayName || data.user
  dbMode.value = true
  gateOn.value = true
  unlockSeq.value += 1
  const redirect = route.query.redirect
  const dest = target || (typeof redirect === 'string' && redirect.startsWith('/') ? redirect : '/consult')
  router.replace(dest)
}

async function submit() {
  const u = username.value.trim()
  if (!u || !password.value || busy.value) return
  busy.value = true
  err.value = ''
  try {
    const res = await login(u, password.value)
    if (!res.ok || !res.data) {
      err.value = res.message ?? '登录失败'
      return
    }
    applyLogin(res.data)
  } finally {
    busy.value = false
  }
}

/** 点选角色 → 弹密钥框 */
function enterDemo(which: 'admin' | 'user') {
  pendingRole.value = which
  judgeKey.value = ''
  keyErr.value = ''
  err.value = ''
  keyVisible.value = true
}

/** 输入密钥后登录对应账号 */
async function submitDemoKey() {
  if (!judgeKey.value || demoBusy.value) return
  demoBusy.value = pendingRole.value
  keyErr.value = ''
  try {
    const res = await demoLogin(pendingRole.value, judgeKey.value.trim())
    if (!res.ok || !res.data) {
      keyErr.value = res.message ?? '密钥错误'
      return
    }
    keyVisible.value = false
    applyLogin(res.data, pendingRole.value === 'admin' ? '/admin' : '/consult')
  } finally {
    demoBusy.value = ''
  }
}
</script>

<template>
  <div class="login-page">
    <div class="login-card">
      <div class="brand-block">
        <div class="brand-title">乐宇法宝</div>
        <div class="brand-sub">法条检索 + 结构化分析 · 本地推理</div>
      </div>
      <h1 class="login-title">登录</h1>

      <form @submit.prevent="submit">
        <label class="field">
          <span>用户名</span>
          <el-input v-model="username" autocomplete="username" placeholder="用户名" :disabled="busy" />
        </label>
        <label class="field">
          <span>密码</span>
          <el-input
            v-model="password" type="password" show-password
            autocomplete="current-password" placeholder="密码" :disabled="busy"
            @keyup.enter="submit"
          />
        </label>
        <el-alert v-if="err" type="error" :closable="false" show-icon :title="err" class="login-err" />
        <el-button type="primary" class="login-btn" :loading="busy" :disabled="!username || !password" @click="submit">
          登录
        </el-button>
      </form>

      <!-- 快速体验：仅在后端开启 demo-enabled 时显示 -->
      <div v-if="demoOn" class="demo-block">
        <div class="demo-sep"><span>快速体验</span></div>
        <p class="demo-hint">选择体验端，输入密钥即可进入（使用独立账号，不影响正式数据）。</p>
        <div class="demo-btns">
          <button type="button" class="demo-btn" :disabled="!!demoBusy" @click="enterDemo('user')">
            <span class="demo-btn-title">用户体验</span>
            <span class="demo-btn-sub">咨询 · 历史 · 报告</span>
          </button>
          <button type="button" class="demo-btn" :disabled="!!demoBusy" @click="enterDemo('admin')">
            <span class="demo-btn-title">管理端体验</span>
            <span class="demo-btn-sub">统计 · 用户 · 治理</span>
          </button>
        </div>
      </div>

      <div class="login-foot">本系统自动生成的内容仅供参考，不构成法律意见。</div>
    </div>

    <!-- 密钥输入弹窗 -->
    <el-dialog
      v-model="keyVisible"
      :title="pendingRole === 'admin' ? '管理端体验' : '用户体验'"
      width="min(400px, 92vw)"
      class="key-dialog"
    >
      <p class="key-hint">请输入密钥，将使用独立的「{{ pendingRole === 'admin' ? 'judge_admin' : 'judge_user' }}」账号进入。</p>
      <el-input
        v-model="judgeKey" type="password" show-password
        placeholder="密钥" autocomplete="off"
        @keyup.enter="submitDemoKey"
      />
      <el-alert v-if="keyErr" type="error" :closable="false" show-icon :title="keyErr" class="key-err" />
      <template #footer>
        <el-button @click="keyVisible = false">取消</el-button>
        <el-button type="primary" :loading="!!demoBusy" :disabled="!judgeKey" @click="submitDemoKey">进入</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.login-page {
  min-height: 100vh;
  display: flex; align-items: center; justify-content: center;
  padding: var(--sp-5);
  background: var(--paper);
}
.login-card {
  width: min(420px, 94vw);
  padding: var(--sp-5);
  background: var(--surface);
  border: 1px solid var(--rule);
  border-radius: var(--r-2);
}
.brand-block { text-align: center; padding-bottom: var(--sp-4); border-bottom: 1px solid var(--rule); margin-bottom: var(--sp-4); }
.brand-title { font-size: var(--fs-lg); font-weight: 600; letter-spacing: .02em; }
.brand-sub { font-size: var(--fs-xs); color: var(--ink-3); margin-top: var(--sp-1); }
.login-title { font-size: var(--fs-md); font-weight: 600; margin: 0 0 var(--sp-1); }
.login-hint { font-size: var(--fs-xs); color: var(--ink-3); line-height: 1.7; margin: 0 0 var(--sp-4); }
.field { display: block; margin-bottom: var(--sp-3); }
.field > span { display: block; font-size: var(--fs-xs); color: var(--ink-2); margin-bottom: 6px; }
.login-err { margin-bottom: var(--sp-3); }
.login-btn { width: 100%; }
/* 快速体验 */
.demo-block { margin-top: var(--sp-5); }
.demo-sep { display: flex; align-items: center; gap: var(--sp-2); color: var(--ink-4); font-size: var(--fs-xs); }
.demo-sep::before, .demo-sep::after { content: ''; flex: 1; height: 1px; background: var(--rule); }
.demo-hint { font-size: var(--fs-xs); color: var(--ink-3); line-height: 1.6; text-align: center; margin: var(--sp-3) 0; }
.demo-btns { display: grid; grid-template-columns: 1fr 1fr; gap: var(--sp-2); }
.demo-btn {
  display: flex; flex-direction: column; gap: 2px; align-items: center; justify-content: center;
  font: inherit; cursor: pointer; padding: var(--sp-3) var(--sp-2);
  background: var(--surface); border: 1px solid var(--rule-strong); border-radius: var(--r-2);
  transition: background .15s, border-color .15s;
}
.demo-btn:hover:not(:disabled) { background: var(--wash); border-color: var(--ink); }
.demo-btn:disabled { opacity: .5; cursor: not-allowed; }
.demo-btn-title { font-size: var(--fs-sm); font-weight: 600; color: var(--ink); }
.demo-btn-sub { font-size: var(--fs-xs); color: var(--ink-3); }
.key-hint { margin: 0 0 var(--sp-3); font-size: var(--fs-xs); color: var(--ink-3); line-height: 1.7; }
.key-err { margin-top: var(--sp-3); }
.login-foot { margin-top: var(--sp-4); padding-top: var(--sp-3); border-top: 1px solid var(--rule); font-size: var(--fs-xs); color: var(--ink-3); line-height: 1.7; text-align: center; }
</style>
