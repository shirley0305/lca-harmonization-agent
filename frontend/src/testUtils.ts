import { vi } from 'vitest'

// 测试用的假后端：按“方法 + 网址”返回预先准备的结果，并记下所有请求。
// 例：fakeBackend({ 'GET /api/v1/projects': [] })；值是函数时可以根据请求体计算返回
// 函数也可以直接返回一个 Response（如流式问答的 SSE 响应）
type Handler = unknown | ((body: unknown) => { status: number; body: unknown } | Response)

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

export function fakeBackend(routes: Record<string, Handler>) {
  const calls: { method: string; url: string; body: unknown }[] = []
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    const body = typeof init?.body === 'string' ? JSON.parse(init.body) : init?.body
    calls.push({ method, url, body })
    const handler = routes[`${method} ${url}`]
    if (handler === undefined) return json({ code: 'not_found', message: 'Not found' }, 404)
    if (typeof handler === 'function') {
      const r = (handler as (b: unknown) => { status: number; body: unknown } | Response)(body)
      return r instanceof Response ? r : json(r.body, r.status)
    }
    return json(handler)
  })
  vi.stubGlobal('fetch', fetchMock)
  return calls
}

// 流式问答（SSE）的响应：events = [事件名, 数据] 的列表
export function sse(events: [string, unknown][]) {
  const text = events.map(([e, d]) => `event: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join('')
  return new Response(text, { headers: { 'Content-Type': 'text/event-stream' } })
}
