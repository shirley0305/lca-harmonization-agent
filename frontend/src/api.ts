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

// ---- 上传预览（#6）：POST /api/v1/files/preview ----

// 和后端 app/file_preview.py 里的 FilePreview 一一对应
export type Cell = string | number | boolean | null

export interface PreviewRow {
  row_number: number // 原文件里的行号（和 Excel 左边的行号一致）
  cells: Cell[]
}

export interface FilePreview {
  filename: string
  file_type: 'xlsx' | 'csv'
  sheets: string[]
  sheet: string
  n_cols: number
  rows: PreviewRow[]
  truncated_rows: boolean
  truncated_cols: boolean
}

// 后端出错时返回 {code, message}；把它包成一个 Error，页面直接显示 message
export class ApiError extends Error {
  code: string
  constructor(code: string, message: string) {
    super(message)
    this.code = code
  }
}

export async function previewFile(file: File, sheet?: string): Promise<FilePreview> {
  // FormData = 浏览器自带的“包裹”，fetch 会把它按 multipart/form-data 发出去
  const form = new FormData()
  form.append('file', file) // 字段名必须叫 file，和后端参数名一致
  const query = sheet ? `?sheet=${encodeURIComponent(sheet)}` : ''

  let response: Response
  try {
    response = await fetch(`/api/v1/files/preview${query}`, { method: 'POST', body: form })
  } catch {
    throw new ApiError('network_error', 'Backend not reachable.')
  }
  const body = await response.json().catch(() => null)
  if (!response.ok) {
    throw new ApiError(
      body?.code ?? 'http_error',
      body?.message ?? `Upload failed (HTTP ${response.status}).`,
    )
  }
  return body as FilePreview
}

// ---- 通用：发 JSON 请求，出错时抛出 ApiError（后端统一返回 {code, message}）----

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(url, {
      ...init,
      headers: { 'Content-Type': 'application/json', ...init?.headers },
    })
  } catch {
    throw new ApiError('network_error', 'Backend not reachable.')
  }
  const body = await response.json().catch(() => null)
  if (!response.ok) {
    throw new ApiError(
      body?.code ?? 'http_error',
      body?.message ?? `Request failed (HTTP ${response.status}).`,
    )
  }
  return body as T
}

// ---- 项目和 datapoint（M0）----

export interface Project {
  id: number
  name: string
  created_at: string
  datapoint_count: number
}

export interface Datapoint {
  id: number
  project_id: number
  name: string
  goal_scope_complete: boolean
}

export const listProjects = () => requestJson<Project[]>('/api/v1/projects')

export const createProject = (name: string) =>
  requestJson<Project>('/api/v1/projects', { method: 'POST', body: JSON.stringify({ name }) })

export const listDatapoints = (projectId: number) =>
  requestJson<Datapoint[]>(`/api/v1/projects/${projectId}/datapoints`)

export const createDatapoint = (projectId: number, name: string) =>
  requestJson<Datapoint>(`/api/v1/projects/${projectId}/datapoints`, {
    method: 'POST',
    body: JSON.stringify({ name }),
  })

// ---- ① Goal & Scope（M0）----

export interface ImpactCategory {
  code: string
  method: string
  name: string
  unit: string
}

// 保存时发送的内容（和后端 GoalScopeIn 一致）
export interface GoalScopeInput {
  goal: string | null
  functional_unit: string
  reference_amount: number
  reference_unit: string
  stages: string[]
  cut_off_rule: string | null
  time_period: string | null
  geography: string | null
  impact_categories: string[]
}

// 读到的内容：没填过的字段是 null（和后端 GoalScopeOut 一致）
export interface GoalScope extends Omit<
  GoalScopeInput,
  'functional_unit' | 'reference_amount' | 'reference_unit'
> {
  datapoint_id: number
  datapoint_name: string
  functional_unit: string | null
  reference_amount: number | null
  reference_unit: string | null
  complete: boolean
}

export const listImpactCategories = () =>
  requestJson<ImpactCategory[]>('/api/v1/impact-categories')

export const getGoalScope = (datapointId: number) =>
  requestJson<GoalScope>(`/api/v1/datapoints/${datapointId}/goal-scope`)

export const saveGoalScope = (datapointId: number, input: GoalScopeInput) =>
  requestJson<GoalScope>(`/api/v1/datapoints/${datapointId}/goal-scope`, {
    method: 'PUT',
    body: JSON.stringify(input),
  })
