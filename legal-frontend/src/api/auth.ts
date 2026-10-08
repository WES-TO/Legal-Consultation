import { ref } from 'vue'

/**
 * 访问口令在前端的**唯一**一处状态。
 *
 * ★ 为什么不是每个请求各自去读 localStorage：口令会因为 401 被清掉，
 *   而"被清掉了"这件事必须**同时**反映到界面上（弹解锁框）和后续请求上
 *   （不再带一个已经被判无效的口令）。散着写的话，最常见的结果是
 *   "解锁框弹出来了，但下一次请求还在带旧口令"，于是每点一下弹一次。
 *
 * ⚠️ 口令存在 localStorage 里，**同源的任何脚本都读得到**。本项目前端是本机
 *   单页应用、没有任何第三方脚本，这个取舍才成立；将来要是引了 CDN 上的东西，
 *   这里要重新想（比如改成只放内存 + 每次刷新重输）。
 */
const STORAGE_KEY = 'legal-pass'

function readStored(): string {
  try {
    return localStorage.getItem(STORAGE_KEY) ?? ''
  } catch {
    // 隐私模式 / 禁用存储：当作"没存过"，而不是让整个应用起不来
    return ''
  }
}

/** 当前口令。空串 = 没录过（或刚被判无效清掉了）*/
export const passphrase = ref(readStored())

/** 解锁框是否可见 —— App.vue 里那个全局 el-dialog 绑的就是它 */
export const unlockVisible = ref(false)

/** 当前身份，来自 `/api/v1/auth/whoami`。空串 = 闸门关着，或还没验证过 */
export const currentUser = ref('')

/**
 * 闸门是否开着。`null` = 还不知道（后端没通）。
 *
 * ★ 与 `currentUser` 是两件事：闸门开着但还没解锁时 `currentUser` 是空串、
 *   这个却是 true —— 界面要显示的是"未解锁"，而不是什么都不显示。
 */
export const gateOn = ref<boolean | null>(null)

/**
 * 解锁成功的次数。**给页面当"重新取数"的信号用**。
 *
 * ⚠️ 不重载整个页面：ConsultView 的案由存在内存里，刷新就没了 ——
 *   用户往往正是打完一长段案情、按下分析才发现口令过期。宁可让订阅了
 *   这个信号的页面自己重取，也不要拿用户刚写的东西去换一致性。
 */
export const unlockSeq = ref(0)

export function setPass(v: string) {
  passphrase.value = v.trim()
  try {
    if (passphrase.value) localStorage.setItem(STORAGE_KEY, passphrase.value)
    else localStorage.removeItem(STORAGE_KEY)
  } catch {
    /* 存不进去也不影响本次会话 —— 只是刷新后要重输 */
  }
}

export function clearPass() {
  setPass('')
}

/** 请求要带的头。没口令时是空对象（**不是**带一个空值） */
export function authHeaders(): Record<string, string> {
  return passphrase.value ? { 'X-Legal-Pass': passphrase.value } : {}
}

/**
 * ★ **任何** 401 都走这里（`client.ts` 的 post/get、`sse.ts` 的流式请求）。
 *
 * 三件事一起做，少一件都会留下不一致的状态：
 *   1. 清掉口令 —— 它已经被判无效了，留着只会让下一个请求再 401 一次；
 *   2. 清掉身份 —— 界面不能还挂着"已解锁 · 张三"；
 *   3. 弹解锁框 —— 否则用户看到的是"列表空的/分析失败"，不知道要做什么。
 *
 * 顺带记下 `gateOn = true`：**401 本身就是"闸门开着"的证据**，
 * 这比再发一次探测请求可靠。
 */
export function onUnauthorized() {
  clearPass()
  currentUser.value = ''
  gateOn.value = true
  unlockVisible.value = true
}
