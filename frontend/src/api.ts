// 调用后端接口的函数都放在这里，页面组件只管显示

export type HealthStatus = 'checking' | 'ok' | 'error'

// GET /api/v1/health：后端在运行就返回 {"status": "ok"}
export async function fetchHealth(): Promise<HealthStatus> {
  try {
    const response = await fetch('/api/v1/health')
    if (!response.ok) return 'error'
    const data: { status?: string } = await response.json()
    return data.status === 'ok' ? 'ok' : 'error'
  } catch {
    return 'error' // 后端没启动、网络不通
  }
}
