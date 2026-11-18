import { ref } from 'vue'

/**
 * 身份状态的唯一一处。
 * 两条通道（迁移期并存）：数据库 token（主，X-Legal-Token）+ 旧口令（兜底，X-Legal-Pass）。
 * 数据库配好时用用户名密码登录页；没配好时退回旧口令解锁弹窗。
 */
const TOKEN_KEY = 'legal-token'
const PASS_KEY = 'legal-pass'

function read(key: string): string {
  try { return localStorage.getItem(key) ?? '' } catch { return '' }
}
function write(key: string, v: string) {
  try { if (v) localStorage.setItem(key, v); else localStorage.removeItem(key) } catch { /* 存不进去不影响本次会话 */ }
}

export const token = ref(read(TOKEN_KEY))
export const passphrase = ref(read(PASS_KEY))

export const currentUser = ref('')
export const role = ref('')
export const displayName = ref('')
/** null=还不知道；true=数据库模式（401 跳登录页），false=旧口令模式（弹解锁框） */
export const dbMode = ref<boolean | null>(null)
export const gateOn = ref<boolean | null>(null)

export const unlockVisible = ref(false)
export const unlockSuppressed = ref(false)
const unlockPending = ref(false)
export const unlockSeq = ref(0)

/** 启动探测是否完成，路由守卫等它。 */
export const bootstrapped = ref(false)
let resolveBoot: (() => void) | null = null
const bootPromise = new Promise<void>((r) => { resolveBoot = r })
export function whenBootstrapped(): Promise<void> { return bootPromise }
export function markBootstrapped() {
  bootstrapped.value = true
  if (resolveBoot) { resolveBoot(); resolveBoot = null }
}

export function setToken(v: string) { token.value = v.trim(); write(TOKEN_KEY, token.value) }
export function setPass(v: string) { passphrase.value = v.trim(); write(PASS_KEY, passphrase.value) }
export function clearPass() { setPass('') }
export function clearIdentity() {
  setToken(''); clearPass()
  currentUser.value = ''; role.value = ''; displayName.value = ''
  unlockSeq.value += 1
}

/** 请求头：token 与口令都带（各自为空就不带），后端优先认 token。 */
export function authHeaders(): Record<string, string> {
  const h: Record<string, string> = {}
  if (token.value) h['X-Legal-Token'] = token.value
  if (passphrase.value) h['X-Legal-Pass'] = passphrase.value
  return h
}

/**
 * 任何 401 都走这里。数据库模式跳 /login；旧口令模式弹解锁框。
 * 用 location.assign 而非 router，避免 auth.ts 依赖 router 造成循环。
 */
export function onUnauthorized() {
  gateOn.value = true
  // 数据库模式（或未确定）统一跳登录页；只有明确旧的口令模式才弹解锁框
  if (dbMode.value !== false) {
    clearIdentity()
    if (window.location.pathname !== '/login') window.location.assign('/login')
    return
  }
  clearPass()
  currentUser.value = ''
  if (unlockSuppressed.value) unlockPending.value = true
  else unlockVisible.value = true
}

export function releaseUnlock() {
  unlockSuppressed.value = false
  if (unlockPending.value) { unlockPending.value = false; unlockVisible.value = true }
}
