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
