import { authHeaders, onUnauthorized } from './auth'
import type { ApiErrorPayload, StageEvent } from './types'

/**
 * 用 fetch + ReadableStream 解析 SSE。
 *
 * 为什么不用 EventSource：
 *   EventSource 只支持 GET，而问题文本可能很长，不适合塞进 URL。
 *
 * ⚠️ SSE 用**空行**分帧 —— 解析时必须同时兼容 \n\n 和 \r\n\r\n，
 *    漏掉一种就会表现为"所有事件挤在一起"或"只收到最后一个"。
 */
export async function streamAnalyse(
  body: { query: string; mode?: string; model?: string | null; save_report?: boolean },
  onEvent: (e: StageEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch('/api/v1/analyse/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
    body: JSON.stringify({ save_report: true, ...body }),
    signal,
  })

  if (!res.ok) {
    // ★ 401 也要走 onUnauthorized（清口令 + 弹解锁框）。**别省这一步**：
    //   流式请求走的不是 client.ts 的 post/get，漏掉它就会出现"解锁框弹出来了，
    //   但点分析还是失败、而且不知道原因"——因为这里原先抛的是一句
    //   光秃秃的 "分析请求失败：HTTP 401"。
    if (res.status === 401) {
      onUnauthorized()
    }
    let msg = `分析请求失败：HTTP ${res.status}`
    try {
      // 网关的 401 体是 {error, message}（见 PassphraseAuthFilter.writeUnauthorized）
      msg = ((await res.json()) as ApiErrorPayload).message ?? msg
    } catch {
      /* 不是 JSON 就用状态码 */
    }
    throw new Error(msg)
  }
  if (!res.body) throw new Error('分析请求没有响应体，无法读取进度流')

  const reader = res.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buf = ''

  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    // stream: true —— 多字节字符可能被切在两个 chunk 之间
    buf += decoder.decode(value, { stream: true })

    let sep: { index: number; length: number } | null
    while ((sep = findSeparator(buf))) {
      const raw = buf.slice(0, sep.index)
      buf = buf.slice(sep.index + sep.length)
      const ev = parseBlock(raw)
      if (ev) onEvent(ev)
    }
  }
}

function findSeparator(buf: string): { index: number; length: number } | null {
  const a = buf.indexOf('\n\n')
  const b = buf.indexOf('\r\n\r\n')
  if (a < 0 && b < 0) return null
  if (a < 0) return { index: b, length: 4 }
  if (b < 0) return { index: a, length: 2 }
  return a < b ? { index: a, length: 2 } : { index: b, length: 4 }
}

function parseBlock(raw: string): StageEvent | null {
  let name = 'message'
  const dataLines: string[] = []

  for (const line of raw.split(/\r?\n/)) {
    if (line.startsWith(':')) continue // 注释 / 保活行
    if (line.startsWith('event:')) name = line.slice(6).trim()
    else if (line.startsWith('data:')) dataLines.push(line.slice(5).trimStart())
  }

  if (!dataLines.length) return null
  try {
    return { event: name, data: JSON.parse(dataLines.join('\n')) } as StageEvent
  } catch {
    console.warn('[sse] 无法解析事件数据：', dataLines.join('\n'))
    return null
  }
}
