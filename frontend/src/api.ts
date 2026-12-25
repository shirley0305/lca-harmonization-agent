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

// 登录过期 / 被退出（后端回 401 not_signed_in）时通知页面回到登录页（见 AuthGate.tsx）
export const SIGNED_OUT_EVENT = 'cradle:signed-out'
function noticeSignedOut(status: number, code?: string) {
  if (status === 401 && code === 'not_signed_in') window.dispatchEvent(new Event(SIGNED_OUT_EVENT))
}

// 后端出错时返回 {code, message}；把它包成一个 Error，页面直接显示 message
export class ApiError extends Error {
  code: string
  constructor(code: string, message: string) {
    super(message)
    this.code = code
  }
}

// 上传文件（multipart/form-data），出错时抛出 ApiError
async function postFile<T>(url: string, file: File, fields?: Record<string, string>): Promise<T> {
  // FormData = 浏览器自带的“包裹”，fetch 会把它按 multipart/form-data 发出去
  const form = new FormData()
  form.append('file', file) // 字段名必须叫 file，和后端参数名一致
  for (const [k, v] of Object.entries(fields ?? {})) form.append(k, v)
  let response: Response
  try {
    response = await fetch(url, { method: 'POST', body: form })
  } catch {
    throw new ApiError('network_error', 'Backend not reachable.')
  }
  const body = await response.json().catch(() => null)
  if (!response.ok) {
    noticeSignedOut(response.status, body?.code)
    throw new ApiError(
      body?.code ?? 'http_error',
      body?.message ?? `Upload failed (HTTP ${response.status}).`,
    )
  }
  return body as T
}

export function previewFile(file: File, sheet?: string): Promise<FilePreview> {
  const query = sheet ? `?sheet=${encodeURIComponent(sheet)}` : ''
  return postFile<FilePreview>(`/api/v1/files/preview${query}`, file)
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
    noticeSignedOut(response.status, body?.code)
    throw new ApiError(
      body?.code ?? 'http_error',
      body?.message ?? `Request failed (HTTP ${response.status}).`,
    )
  }
  return body as T
}

// ---- 登录和用户（NFR-09）：/auth/*、/users（只有管理员）----

export type Role = 'researcher' | 'reviewer' | 'admin'

export interface User {
  id: number
  name: string
  email: string
  role: Role
  must_change_password: boolean
  is_active: boolean
  last_login_at: string | null
}

export const ROLE_LABELS: Record<Role, string> = { researcher: 'Researcher', reviewer: 'Reviewer', admin: 'Admin' }

export const getMe = () => requestJson<User>('/api/v1/auth/me')

export const signIn = (email: string, password: string, remember: boolean) =>
  requestJson<User>('/api/v1/auth/login', { method: 'POST', body: JSON.stringify({ email, password, remember }) })

export const signOut = () => fetch('/api/v1/auth/logout', { method: 'POST' }).catch(() => undefined)

export const changePassword = (currentPassword: string, newPassword: string) =>
  requestJson<User>('/api/v1/auth/password', {
    method: 'POST',
    body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
  })

// 注册、忘记密码（不需要登录）
export const getAuthOptions = () => requestJson<{ allow_sign_up: boolean }>('/api/v1/auth/options')

export const signUp = (name: string, email: string, password: string) =>
  requestJson<User>('/api/v1/auth/signup', { method: 'POST', body: JSON.stringify({ name, email, password }) })

export const requestPasswordReset = (email: string) =>
  requestJson<{ sent: boolean }>('/api/v1/auth/forgot', { method: 'POST', body: JSON.stringify({ email }) })

// 打开邮件里的链接时先核对：有效返回邮箱；过期或用过 → ApiError（code = reset_link_invalid）
export const checkResetLink = (token: string) =>
  requestJson<{ email: string }>('/api/v1/auth/reset/check', { method: 'POST', body: JSON.stringify({ token }) })

export const resetPassword = (token: string, newPassword: string) =>
  requestJson<User>('/api/v1/auth/reset', {
    method: 'POST',
    body: JSON.stringify({ token, new_password: newPassword }),
  })

export const listUsers = () => requestJson<User[]>('/api/v1/users')

export interface NewPassword {
  user: User
  temporary_password: string // 只显示这一次
}

export const addUser = (name: string, email: string, role: Role) =>
  requestJson<NewPassword>('/api/v1/users', { method: 'POST', body: JSON.stringify({ name, email, role }) })

export const updateUser = (userId: number, patch: { role?: Role; is_active?: boolean; name?: string }) =>
  requestJson<User>(`/api/v1/users/${userId}`, { method: 'PATCH', body: JSON.stringify(patch) })

export const resetUserPassword = (userId: number) =>
  requestJson<NewPassword>(`/api/v1/users/${userId}/reset-password`, { method: 'POST' })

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
  // 12/15 阶段分摊：这份研究的量 ÷ 整个组织的量（如合同人日 ÷ 全公司年人日）。不带 = 不改；带了 = 按列表设置
  allocations?: StageAllocation[]
}

export interface StageAllocation {
  stage: string
  amount: number
  total: number
  basis: string | null
  share?: number // 读回来时有：amount ÷ total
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
  // 导入的 Matrix 里的换算系数（Conversion 列）：1 单位最终服务 = conversion_factor 个功能单位
  file_reference: { filename: string; flow_name: string | null; conversion_factor: number } | null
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

// ---- 导入 Matrix（#7）：POST /datapoints/{id}/files，GET /datapoints/{id}/activities ----

// 和后端 app/api/inventory.py 的 ImportResult 一致
export interface ImportResult {
  source_file_id: number
  sheet: string
  // 技术矩阵 / 活动清单（专业服务）/ 问卷式计算表（一个合同一张表）
  layout: 'iso_matrix' | 'activity_list' | 'calculation_sheet' | 'mapped_table' | 'report_tables'
  activities: number
  links: number
  stages: string[]
  stages_adopted: boolean // true = 文件里的阶段被写进了 Goal & Scope
  replaced: boolean // true = 替换了同名文件的上一次导入
  unmatched_stages: string[]
  reference_flow: { name: string; unit: string; conversion_factor: number | null } | null
  // 文件里读到的分摊（专业服务 Matrix：合同人日 ÷ 全公司年人日）；applied = 已存到 Goal & Scope 的阶段上
  allocation?: { stage: string; amount: number; total: number; basis: string | null } | null
  allocation_applied?: boolean
  empty_rows: number
  warnings: string[]
}

export interface Activity {
  id: number
  source_file_id: number | null
  source_row: number | null // Excel 行号
  name: string
  quantity: number | null
  unit: string | null
  std_quantity: number | null // 标准化后的数量和单位（单位认不出时为 null）
  std_unit: string | null
  flow_type: string | null
  category: string | null // Agent 分的类（或研究员改的），如 "Electricity (Office)"
  stage: string | null // 文件里写的阶段
  stage_id: number | null // 对应的 Goal & Scope 阶段；对应不上为 null
  process_id: number | null
  ghg_scope?: GhgScope | null // FR-35：还没分类时为 null
}

// GHG scope（FR-35）：Scope 1 / 2 / 3 的各类别，规则建议、研究员可以改
export interface GhgScope {
  code: string // "1"、"2"、"3.7"
  label: string // "Scope 3 · 7 Employee commuting"
  reason: string
  sure: boolean // false = 规则拿不准（车是不是公司的），请研究员确认
  by: 'rule' | 'researcher'
}

export const listGhgScopes = () => requestJson<{ code: string; label: string }[]>('/api/v1/ghg-scopes')

// code = null：回到规则建议
export const setGhgScope = (activityId: number, code: string | null) =>
  requestJson<Activity>(`/api/v1/activities/${activityId}/ghg-scope`, {
    method: 'PUT',
    body: JSON.stringify({ code }),
  })

// sheet = 预览里选着的工作表：计算表一个合同一张，靠它选；不是活动表时后端自动找
// mapping = 研究员确认的列映射（#7 ①）：专家版式以外的表按它一行一条活动读
export const importMatrix = (
  datapointId: number,
  file: File,
  sheet?: string,
  mapping?: ColumnMapping,
) =>
  postFile<ImportResult>(
    `/api/v1/datapoints/${datapointId}/files${sheet ? `?sheet=${encodeURIComponent(sheet)}` : ''}`,
    file,
    mapping ? { mapping: JSON.stringify(mapping) } : undefined,
  )

// ---- 表头识别 + 列映射（#7 ①，FR-03）：POST /files/columns ----

export interface ColumnGuess {
  index: number // 0 起算的列号
  label: string
  role: string // name / quantity / unit / stage / process / flow_type / ignore
  confidence: number
  source: string // rule / content / llm / none
  needs_review: boolean
}

export interface ColumnGuessResult {
  sheet: string
  layout: string | null // 专家三种版式之一 → 直接导入；null → 按列映射导入
  header_row: number | null
  columns: ColumnGuess[]
  roles: Record<string, string> // 含义 → 说明
  warnings: string[]
}

export interface ColumnMapping {
  header_row: number
  columns: Record<string, string> // 列号 → 含义
}

export function guessColumns(file: File, sheet?: string, headerRow?: number): Promise<ColumnGuessResult> {
  const query = new URLSearchParams()
  if (sheet) query.set('sheet', sheet)
  if (headerRow) query.set('header_row', String(headerRow))
  const q = query.toString()
  return postFile<ColumnGuessResult>(`/api/v1/files/columns${q ? `?${q}` : ''}`, file)
}

export const listActivities = (datapointId: number) =>
  requestJson<Activity[]>(`/api/v1/datapoints/${datapointId}/activities`)

// 导入过的文件（一个文件 = 一次导入），可以整次删除
export interface ImportedFile {
  id: number
  filename: string
  layout: string | null // iso_matrix / activity_list / calculation_sheet
  sheet: string | null
  uploaded_at: string
  activities: number
}

export const listImportedFiles = (datapointId: number) =>
  requestJson<ImportedFile[]>(`/api/v1/datapoints/${datapointId}/files`)

// 12/15 删除一份研究（只有管理员；要输入研究名称确认）
export const deleteDatapoint = (datapointId: number, confirmName: string) =>
  requestJson<{ datapoint_id: number; activities_deleted: number }>(`/api/v1/datapoints/${datapointId}`, {
    method: 'DELETE',
    body: JSON.stringify({ confirm_name: confirmName }),
  })

export const deleteImport = (datapointId: number, fileId: number) =>
  requestJson<{ source_file_id: number; activities_deleted: number }>(
    `/api/v1/datapoints/${datapointId}/files/${fileId}`,
    { method: 'DELETE' },
  )

// ---- Process Map（M8）：GET /datapoints/{id}/process-map ----

export interface MapStage {
  id: number
  name: string
  seq: number
  allocation_share?: number | null // 12/15：结果里只算这一部分；图上是原始量
}

export interface MapProcess {
  id: number
  name: string
  stage_id: number | null // 对不上 Goal & Scope 的阶段时为 null
  seq: number
}

export interface MapFlow {
  id: number // 活动 id
  process_id: number | null
  name: string
  flow_type: string | null
  quantity: number | null
  unit: string | null
  mapping_status: string // not_matched / suggested / approved / rejected
}

export interface MapLink {
  id: number
  from_process_id: number
  to_process_id: number
  flow_name: string
  amount: number
  unit: string | null
}

export interface ProcessMap {
  datapoint_id: number
  stages: MapStage[]
  processes: MapProcess[]
  flows: MapFlow[]
  links: MapLink[]
}

export const getProcessMap = (datapointId: number) =>
  requestJson<ProcessMap>(`/api/v1/datapoints/${datapointId}/process-map`)

// ---- Agent 运行（#7 分类）：启动后在后台跑，前端轮询进度 ----

export type RunStatus = 'queued' | 'running' | 'succeeded' | 'failed'

export interface AgentRun {
  id: number
  datapoint_id: number
  kind: string
  status: RunStatus
  model: string | null
  total: number
  processed: number
  tokens: number
  error: string | null
  started_at: string
  finished_at: string | null
}

export const isActive = (run: AgentRun | null) =>
  run !== null && (run.status === 'queued' || run.status === 'running')

export type RunKind = 'classify' | 'match' // 分类 / 因子匹配

// scope：all = 全部重跑；missing = 只补还没有结果的（已有结果的不动，省 token）
export type RunScope = 'all' | 'missing'

export const startRun = (datapointId: number, kind: RunKind, scope: RunScope = 'all') =>
  requestJson<AgentRun>(`/api/v1/datapoints/${datapointId}/runs`, {
    method: 'POST',
    body: JSON.stringify({ kind, scope }),
  })

export const getRun = (runId: number) => requestJson<AgentRun>(`/api/v1/runs/${runId}`)

export const getLatestRun = (datapointId: number, kind: RunKind) =>
  requestJson<AgentRun | null>(`/api/v1/datapoints/${datapointId}/runs/latest?kind=${kind}`)

export const listCategories = () => requestJson<string[]>('/api/v1/categories')

export const setCategory = (activityId: number, category: string | null) =>
  requestJson<{ id: number; category: string | null; ghg_scope: GhgScope | null }>(`/api/v1/activities/${activityId}`, {
    method: 'PATCH',
    body: JSON.stringify({ category }),
  })

// ---- 因子匹配结果（#8）：每条活动的 Agent 建议 ----

export interface Factor {
  id: number
  code: string
  name: string
  unit: string
  geography: string | null
  source: string
}

export interface Suggestion {
  rank: number
  confidence: number // 0–1
  reason: string
  factor: Factor
}

// 待审的行需要重点看的原因（后端 app/api/mappings.py）
export type Attention = 'no_suggestion' | 'no_suitable_factor' | 'low_confidence' | 'unit_mismatch'

export interface Mapping {
  id: number
  activity_id: number
  status: 'suggested' | 'approved' | 'rejected' // 待审 / 已接受因子 / 已确认没有合适因子
  no_suitable_factor: boolean
  no_suggestion: boolean // 请求失败，重新运行会再试
  changed_from_agent: boolean // 最终选择和 Agent 的第 1 名不同
  reviewed_at: string | null
  chosen: Factor | null // 预填的第 1 名（或研究员改过的）
  confidence: number | null // 预填因子的置信度（从因子库搜来的没有）
  attention: Attention[] // 已审核的行只会有 unit_mismatch
  suggestions: Suggestion[] // 最近一次运行的 Top-3
  unit: string | null // 活动的单位（标准化后的）
  conversion: Conversion | null // 单位和因子不同时的换算；相同或缺换算时为 null
  converted_quantity: number | null // 换算成因子单位后的数量；缺换算时为 null
}

// 活动单位 → 因子单位：1 from_unit = factor to_unit
export interface Conversion {
  from_unit: string
  to_unit: string
  factor: number
  source: string
  automatic: boolean // true = 按单位定义（kWh → MJ）；false = 研究员填的
}

export type MappingSort = 'activity' | 'attention'

export const listMappings = (datapointId: number, sort: MappingSort = 'activity') =>
  requestJson<Mapping[]>(`/api/v1/datapoints/${datapointId}/mappings?sort=${sort}`)

// ---- 审核（#9）----

// accept 接受预填的 / choose 改选一个因子 / no_suitable 标“没有合适因子” / reopen 撤销审核
export type ReviewAction = 'accept' | 'choose' | 'no_suitable' | 'reopen'

export const reviewMapping = (mappingId: number, action: ReviewAction, factorId?: number) =>
  requestJson<Mapping>(`/api/v1/mappings/${mappingId}`, {
    method: 'PATCH',
    body: JSON.stringify(factorId === undefined ? { action } : { action, factor_id: factorId }),
  })

// FR-10：手动录入一个因子（存进因子库，来源 Researcher-entered）并选给这一行
export interface ManualFactorInput {
  name: string
  unit: string
  geography: string | null
  values: Record<string, number> // 指标编号 → 每单位的值，如 { gwp100: 2.3 }
  reference: string // 值从哪来（必填）
}

export const enterFactor = (mappingId: number, manual: ManualFactorInput) =>
  requestJson<Mapping>(`/api/v1/mappings/${mappingId}`, {
    method: 'PATCH',
    body: JSON.stringify({ action: 'manual', manual }),
  })

export const setConversion = (mappingId: number, factor: number, source: string) =>
  requestJson<Mapping>(`/api/v1/mappings/${mappingId}/conversion`, {
    method: 'PUT',
    body: JSON.stringify({ factor, source }),
  })

export const removeConversion = (mappingId: number) =>
  requestJson<Mapping>(`/api/v1/mappings/${mappingId}/conversion`, { method: 'DELETE' })

export const confirmMappings = (datapointId: number, mappingIds: number[]) =>
  requestJson<{ confirmed: number; skipped: number[] }>(
    `/api/v1/datapoints/${datapointId}/mappings/confirm`,
    { method: 'POST', body: JSON.stringify({ mapping_ids: mappingIds }) },
  )

// q 和 source 可以只给一个（12/15：Emission factors 页按来源筛选）
export const searchFactors = (q: string, source?: string) =>
  requestJson<Factor[]>(
    `/api/v1/factors?q=${encodeURIComponent(q)}${source ? `&source=${encodeURIComponent(source)}` : ''}`,
  )

export const listFactorSources = () => requestJson<{ name: string; factors: number }[]>('/api/v1/factor-sources')

// 12/15：Emission factors 页加因子（不选给哪条活动）
export const addFactor = (factor: ManualFactorInput) =>
  requestJson<Factor>('/api/v1/factors', { method: 'POST', body: JSON.stringify(factor) })

export interface AuditEntry {
  id: number
  entity: string // ef_mapping / activity
  entity_id: number
  activity_id: number
  activity: string
  action: string // accept / choose / no_suitable / reopen / batch_accept / set_category
  before: Record<string, unknown> | null
  after: Record<string, unknown> | null
  actor: string
  at: string
}

export const getAuditLog = (datapointId: number) =>
  requestJson<AuditEntry[]>(`/api/v1/datapoints/${datapointId}/audit-log`)

// ---- 结果（M4，#11）：GET /api/v1/datapoints/{id}/results ----

// 一条 flow 算不出结果的原因（和后端 app/lcia.py 一致）
export type MissingReason =
  | 'not_matched'
  | 'not_reviewed'
  | 'no_suitable_factor'
  | 'no_quantity'
  | 'unit_mismatch'
  | 'no_value'

export interface CategoryResult {
  code: string
  method: string
  name: string
  unit: string
  total: number // 整个参考流的总量
  per_fu: number // 每功能单位
  coverage: {
    flows: number
    with_value: number
    share: number // 0–1
    missing: Partial<Record<MissingReason, number>>
  }
}

export interface ResultFlow {
  activity_id: number
  name: string
  flow_type: string | null
  category: string | null
  quantity: number | null
  unit: string | null
  factor: { id: number; code: string; name: string; unit: string; source: string } | null
  conversion_factor: number | null
  converted_quantity: number | null
  impacts: Record<string, number | null> // 指标代码 → 每功能单位
  missing: Record<string, MissingReason>
  allocation_share?: number // 所在阶段的分摊份额；不分摊 = 1
}

export interface ResultProcess {
  id: number | null
  name: string
  totals: Record<string, number>
  flows: ResultFlow[]
}

export interface ResultStage {
  id: number | null
  name: string
  totals: Record<string, number>
  processes: ResultProcess[]
}

export interface Results {
  datapoint_id: number
  functional_unit: string | null
  reference_amount: number
  reference_unit: string | null
  categories: CategoryResult[]
  stages: ResultStage[]
  warnings: string[]
}

export const getResults = (datapointId: number) =>
  requestJson<Results>(`/api/v1/datapoints/${datapointId}/results`)

// ---- 结果解读（M6，#19）：GET /api/v1/datapoints/{id}/interpretation ----

export interface Hotspot {
  stages: string[] // 列
  categories: string[] // 行
  cells: { stage: string; category: string; value: number }[] // 没列出的格子 = 0
}

export interface FlowRef {
  activity_id: number
  name: string
  stage: string
}

export interface Interpretation {
  datapoint_id: number
  category: string
  unit: string
  total: number // 每功能单位
  tier1: Hotspot
  tier2: Hotspot
  ghg: Hotspot // 行 = GHG scope（FR-35），如 "Scope 3 · 7 Employee commuting"
  top_contributors: (FlowRef & { category: string | null; value: number; share: number })[]
  missing: Partial<Record<MissingReason, FlowRef[]>>
  coverage: { code: string; name: string; unit: string; coverage: CategoryResult['coverage'] }[]
}

export const getInterpretation = (datapointId: number, category: string) =>
  requestJson<Interpretation>(
    `/api/v1/datapoints/${datapointId}/interpretation?category=${encodeURIComponent(category)}`,
  )

// ---- 导出（M5，#12）：GET /api/v1/datapoints/{id}/export?format=xlsx|json&allow_open= ----

export type ExportFormat = 'xlsx' | 'json'

// 还有没审核的行时后端返回 409 unreviewed_rows，带条数（页面先问研究员是否仍要导出）
export class UnreviewedRowsError extends ApiError {
  unreviewed: number
  constructor(message: string, unreviewed: number) {
    super('unreviewed_rows', message)
    this.unreviewed = unreviewed
  }
}

export async function downloadExport(
  datapointId: number,
  format: ExportFormat,
  allowOpen = false,
): Promise<{ blob: Blob; filename: string }> {
  const url = `/api/v1/datapoints/${datapointId}/export?format=${format}&allow_open=${allowOpen}`
  let response: Response
  try {
    response = await fetch(url)
  } catch {
    throw new ApiError('network_error', 'Backend not reachable.')
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    noticeSignedOut(response.status, body?.code)
    if (body?.code === 'unreviewed_rows') throw new UnreviewedRowsError(body.message, body.unreviewed)
    throw new ApiError(body?.code ?? 'http_error', body?.message ?? `Export failed (HTTP ${response.status}).`)
  }
  // 文件名取后端的 Content-Disposition（如 Pro_test_lca_export.xlsx）
  const match = /filename="([^"]+)"/.exec(response.headers.get('Content-Disposition') ?? '')
  return { blob: await response.blob(), filename: match?.[1] ?? `lca_export.${format}` }
}

// ---- Dashboard（M7，FR-32）：GET /dashboard ----

export type NextStep = 'goal_scope' | 'upload' | 'match' | 'review' | 'results'

export interface DashboardRow {
  project_id: number
  project_name: string
  datapoint_id: number
  datapoint_name: string
  goal_scope_complete: boolean
  functional_unit: string | null
  files: number
  activities: number
  classified?: number // 有类别的活动（12/16）
  matched: number // 有映射
  reviewed: number // approved + rejected
  to_review: number // suggested
  headline: {
    code: string
    name: string
    unit: string
    per_fu: number
    reference_unit: string | null
    flows: number
    counted: number
  } | null
  next_step: NextStep
}

export const getDashboard = () => requestJson<DashboardRow[]>('/api/v1/dashboard')


// ---- 敏感性分析（S5，FR-31）：GET /api/v1/datapoints/{id}/sensitivity[/{activity_id}] ----

export interface SensitivityResult {
  flow_value: number | null // 每功能单位
  total: number | null // 用这个因子时的总量（每功能单位）
  change: number | null // 相对现在总量的变化，0.1 = +10%
  missing: MissingReason | null // 算不出的原因
}

export interface SensitivityOption {
  factor: Factor
  current: boolean // 研究员现在选的
  rank: number | null // Agent 给的名次；研究员自己选的为 null
  confidence: number | null
  conversion: number | null
  results: Record<string, SensitivityResult> // 指标代码 → 结果
}

export interface SensitivityCategory {
  code: string
  name: string
  unit: string
  total: number // 现在的总量（每功能单位）
}

export interface FlowSensitivity {
  activity_id: number
  name: string
  stage: string
  quantity: number | null
  unit: string | null
  counted: boolean
  swing: Record<string, number> // 指标代码 → 换因子后总量最大变化（绝对值）
  options: SensitivityOption[]
}

export interface Sensitivity {
  datapoint_id: number
  category: string
  categories: SensitivityCategory[]
  flows: FlowSensitivity[]
}

export const getSensitivity = (datapointId: number, category: string, top = 10) =>
  requestJson<Sensitivity>(
    `/api/v1/datapoints/${datapointId}/sensitivity?category=${encodeURIComponent(category)}${top === 10 ? '' : `&top=${top}`}`,
  )

// 不确定性分析（FR-34）：DQR 分 → 每条 flow 的波动（pedigree）→ Monte Carlo 的 95% 范围
export interface UncertaintyFlow {
  activity_id: number
  name: string
  value: number // 每功能单位
  share: number
  scores: Record<DqrDimension, number | null>
  spread_share: number // 对范围宽度的贡献
}

export interface Uncertainty {
  datapoint_id: number
  category: string
  total: number
  low: number // 2.5%
  median: number
  high: number // 97.5%
  runs: number
  histogram: { low: number; high: number; runs: number }[]
  flows: UncertaintyFlow[] // 贡献大的在前
  flows_defaulted: number
  default_score: number
  basic_factor: number
}

export const getUncertainty = (datapointId: number, category: string) =>
  requestJson<Uncertainty>(`/api/v1/datapoints/${datapointId}/uncertainty?category=${encodeURIComponent(category)}`)

export const getFlowSensitivity = (datapointId: number, activityId: number) =>
  requestJson<FlowSensitivity & { categories: SensitivityCategory[] }>(
    `/api/v1/datapoints/${datapointId}/sensitivity/${activityId}`,
  )

// ---- 数据质量（S1，FR-17）：GET /api/v1/datapoints/{id}/data-quality、PUT /api/v1/activities/{id}/data-quality ----

export type DqrDimension = 'technological' | 'temporal' | 'geographical' | 'completeness' | 'reliability'

export interface DqrRating {
  score: number | null // 1 最好 – 5 最差；还没选因子时看因子的维度为 null
  reason: string
  by: 'rule' | 'researcher'
  suggested_score: number | null // 规则建议的分（研究员改过时 = 改之前的建议）
  suggested_reason: string
}

export interface ActivityQuality {
  activity_id: number
  name: string
  stage: string | null
  factor: string | null
  factor_geography: string | null
  impact: number | null // 所选指标下每功能单位的影响；没算进结果时为空
  share: number | null // 占总量的比例
  ratings: Record<DqrDimension, DqrRating>
}

export interface DataQuality {
  datapoint_id: number
  dimensions: DqrDimension[]
  activities: ActivityQuality[]
  summary: { category: string; dimensions: Record<DqrDimension, { score: number | null; flows: number }> } | null
  note: string | null
}

export const getDataQuality = (datapointId: number, category: string) =>
  requestJson<DataQuality>(`/api/v1/datapoints/${datapointId}/data-quality?category=${encodeURIComponent(category)}`)

// 只发改动的维度：{score, reason} = 研究员的分；null = 回到规则建议
export const setDataQuality = (
  activityId: number,
  changes: Partial<Record<DqrDimension, { score: number; reason: string } | null>>,
) =>
  requestJson<ActivityQuality>(`/api/v1/activities/${activityId}/data-quality`, {
    method: 'PUT',
    body: JSON.stringify(changes),
  })

// ---- 自动发现的数据问题（FR-16）：符号写反、单位和名字对不上、重复… 研究员可以确认“没问题” ----

export type DataCheckType =
  | 'sign'
  | 'draft_row'
  | 'estimated_quantity'
  | 'unknown_unit'
  | 'name_unit'
  | 'duplicate'
  | 'factor_kind'

export interface DataIssue {
  activity_id: number
  activity: string
  stage: string | null
  process: string | null
  source_row: number | null // 原文件里的行号
  type: DataCheckType
  title: string // 短标题
  message: string // 原因
  dismissed: boolean
}

export interface DataChecks {
  open: number
  dismissed: number
  issues: DataIssue[]
}

export const getDataChecks = (datapointId: number) =>
  requestJson<DataChecks>(`/api/v1/datapoints/${datapointId}/data-checks`)

// dismissed = true 时必须写一句说明；false 是撤销确认
export const dismissDataCheck = (activityId: number, type: DataCheckType, dismissed: boolean, note?: string) =>
  requestJson<DataChecks>(`/api/v1/activities/${activityId}/data-checks/${type}`, {
    method: 'PUT',
    body: JSON.stringify({ dismissed, note }),
  })

// ---- 数量的推算过程（第 6 项）：计算表里每个数量用到的参数、来源和公式；改参数后按原公式重算 ----

export type ParameterKind = 'company' | 'assumption' | 'reference' | 'calculated' | 'not_stated' | 'other_sheet'

export interface DerivationStep {
  cell: string
  label: string
  value: number | null
  original: number | null
  text: string | null
  unit: string
  kind: ParameterKind
  source: string
  note: string
  formula: string | null
  expression: string | null // 人能看懂的公式
  editable: boolean
  changed: boolean
  change_note: string | null
  changed_by: string | null
  changed_at: string | null
}

export interface Derivation {
  activity_id: number
  available: boolean
  reason: string | null
  sheet: string | null
  cell: string | null
  formula: string | null
  expression: string | null
  quantity: number | null
  original_quantity: number | null
  unit: string | null
  steps: DerivationStep[]
}

export interface ParameterChange {
  derivation: Derivation
  changed: { activity_id: number; name: string; before: number | null; after: number }[]
}

export const getDerivation = (activityId: number) =>
  requestJson<Derivation>(`/api/v1/activities/${activityId}/derivation`)

// value = null：改回文件里的值
export const changeParameter = (activityId: number, cell: string, value: number | null, note: string) =>
  requestJson<ParameterChange>(`/api/v1/activities/${activityId}/derivation/${encodeURIComponent(cell)}`, {
    method: 'PUT',
    body: JSON.stringify({ value, note }),
  })

// ---- 研究问答（C1，FR-22）：侧栏 Ask，每一页都能问；Agent 自己查工具，回答注明依据的活动 ----

export interface AskAnswer {
  question: string
  answer: string
  activities: { activity_id: number; name: string; stage: string | null }[]
  steps: { tool: string; args: Record<string, unknown>; error: string | null }[]
  tokens: number
  // 回答下面的小条形图（数字来自工具，不经过 LLM）；没有可画的为 null
  chart?: AskChart | null
  // 12/14 数字核对：重答一次后仍找不到出处的数（后端 grounding.py）；页面提醒研究员先核对
  unverified_numbers?: number[]
  // 12/14 方法说明（RAG）：回答依据的小节；label = “文档 › 小节”，path = docs/methodology/… 文件
  sources?: { label: string; path: string }[]
  // 12/18 Agent 提议、等研究员确认的动作（后端 app/agent/actions.py）；没有为 null
  proposal?: AskProposal | null
  // 12/25 存在服务器上的哪个对话里（下一问带上它）；对话最早几轮已经压缩成摘要
  conversation_id?: number | null
  summarized_turns?: number
}

// 12/18 human-in-the-loop：Agent 只能提议；研究员看过这些行、点 Confirm 才执行。token 原样交回确认接口
export interface AskProposal {
  action: 'accept_suggestions'
  token: string
  count: number
  rows: {
    mapping_id: number
    activity_id: number
    activity: string
    stage: string | null
    factor: string
    unit: string
    confidence: number | null
  }[]
  expires_at: string
}

export interface AskActionSkipped {
  mapping_id: number
  reason: string
}

export const confirmAskAction = (datapointId: number, token: string) =>
  requestJson<{ accepted: number[]; skipped: AskActionSkipped[]; undo_token: string | null }>(
    `/api/v1/datapoints/${datapointId}/ask/actions/confirm`,
    { method: 'POST', body: JSON.stringify({ token }) },
  )

export const undoAskAction = (datapointId: number, token: string) =>
  requestJson<{ reopened: number[]; skipped: AskActionSkipped[] }>(
    `/api/v1/datapoints/${datapointId}/ask/actions/undo`,
    { method: 'POST', body: JSON.stringify({ token }) },
  )

export interface AskChart {
  title: string
  kind: 'share' | 'change' // 占比 / 换因子后总量的变化（有正有负）
  rows: { label: string; activity_id: number | null; value: number; text: string }[]
}

// 前几轮的问题和回答（追问用）。12/25 起对话存在服务器：接着一个对话问时只带 conversation_id，这个只在没有对话时用
export interface AskTurn {
  question: string
  answer: string
}

// page：研究员在哪一页提问（overview / goal_scope / inventory / review / results）
export const askQuestion = (datapointId: number, question: string, page?: string, history: AskTurn[] = []) =>
  requestJson<AskAnswer>(`/api/v1/datapoints/${datapointId}/ask`, {
    method: 'POST',
    body: JSON.stringify({ question, page, history }),
  })

export interface AskStreamHandlers {
  onStep?: (step: { tool: string; args: Record<string, unknown> }) => void // 开始查一个工具
  onText?: (text: string) => void // 回答的一小段文字
  onReset?: () => void // 刚才的文字不算（模型又去查工具了）
}

// 流式问答（12/11）：POST …/ask/stream，服务器用 SSE（Server-Sent Events）边算边推：
// event: step / text / reset / done / error，每条一个 JSON。EventSource 只能 GET，所以用 fetch 读响应流自己拆。
export async function askQuestionStream(
  datapointId: number,
  question: string,
  page: string | undefined,
  history: AskTurn[],
  handlers: AskStreamHandlers,
  conversationId?: number | null, // 12/25 接着服务器上的这个对话问（历史由服务器取）
): Promise<AskAnswer> {
  let response: Response
  try {
    response = await fetch(`/api/v1/datapoints/${datapointId}/ask/stream`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(
        conversationId ? { question, page, conversation_id: conversationId } : { question, page, history },
      ),
    })
  } catch {
    throw new ApiError('network_error', 'Backend not reachable.')
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    noticeSignedOut(response.status, body?.code)
    throw new ApiError(body?.code ?? 'http_error', body?.message ?? `Request failed (HTTP ${response.status}).`)
  }
  let result: AskAnswer | undefined
  const handle = (block: string) => {
    let event = 'message'
    let data = ''
    for (const line of block.split('\n')) {
      if (line.startsWith('event: ')) event = line.slice(7)
      else if (line.startsWith('data: ')) data += line.slice(6)
    }
    if (!data) return
    const payload = JSON.parse(data)
    if (event === 'step') handlers.onStep?.(payload)
    else if (event === 'text') handlers.onText?.(payload.text)
    else if (event === 'reset') handlers.onReset?.()
    else if (event === 'done') result = payload as AskAnswer
    else if (event === 'error') throw new ApiError(payload.code ?? 'llm_unavailable', payload.message ?? 'Could not get an answer.')
  }
  // 一条消息以空行结束；网络上一段可能只有半条，所以攒在 buffer 里，凑齐一条处理一条
  let buffer = ''
  const reader = response.body?.getReader()
  if (reader) {
    const decoder = new TextDecoder()
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      let end: number
      while ((end = buffer.indexOf('\n\n')) >= 0) {
        handle(buffer.slice(0, end))
        buffer = buffer.slice(end + 2)
      }
    }
  } else {
    buffer = await response.text()
  }
  for (const block of buffer.split('\n\n')) if (block.trim()) handle(block)
  if (!result) throw new ApiError('stream_ended', 'The answer was cut off. Try asking again.')
  return result
}

// ---------- 12/25 问答对话（存在服务器；每个人只看得到自己的） ----------

export interface AskConversation {
  id: number
  datapoint_id: number
  title: string // 第一个问题
  turns: number
  summarized_turns: number
  updated_at: string | null
}

export const listAskConversations = (datapointId: number) =>
  requestJson<AskConversation[]>(`/api/v1/datapoints/${datapointId}/ask/conversations`)

export const getAskConversation = (conversationId: number) =>
  requestJson<AskConversation & { items: { question: string; answer: AskAnswer }[] }>(
    `/api/v1/ask/conversations/${conversationId}`,
  )

export const deleteAskConversation = (conversationId: number) =>
  requestJson<null>(`/api/v1/ask/conversations/${conversationId}`, { method: 'DELETE' })

// ---------- 12/20 AI evaluation 页（GET /api/v1/ai-evaluation）：评估脚本写的汇总数字；某项没测过 = null ----------

export interface CalibrationBin {
  range: [number, number]
  n: number
  mean_confidence: number
  accuracy: number
  ci95: [number, number]
}
export interface CalibrationThreshold {
  threshold: number
  share: number
  n: number
  accuracy: number | null
}
export interface Calibration {
  date?: string
  model?: string
  activities: number
  top1_accuracy: number
  auroc: number | null
  ece: number
  bins: CalibrationBin[]
  thresholds: CalibrationThreshold[]
  target: number
  lowest_threshold_meeting_target: number | null
}
export interface BadcaseGroup {
  activities: number
  top1_accuracy: number | null
  retrieval_miss: number
  ranked_out: number
  near_miss: number
  declined: number
}
export interface Badcases {
  date?: string
  model?: string
  activities: number
  wrong_top1: number
  causes: Record<'retrieval_miss' | 'ranked_out' | 'near_miss' | 'declined', { n: number; share_of_wrong: number | null }>
  confident_wrong: { threshold: number; n: number; share_of_confident: number | null }
  by_unit: Record<string, BadcaseGroup>
  by_industry: Record<string, BadcaseGroup>
  hard_for_all_models?: { models: string[]; n: number; share_of_wrong: number | null }
}
export interface Harmonization {
  date?: string
  tables: number
  header_row_found: number
  columns: { wrong_and_not_flagged: number; total: number }
  import_without_any_review: { tables_fully_correct: number }
  import_after_fixing_flagged_columns: { tables_fully_correct: number }
  columns_to_check_per_table: number
}
export interface RunCosts {
  date?: string
  runs: number
  by_kind: Record<string, { runs: number; median_activities: number; median_seconds_per_activity: number }>
  estimate_for_70_activities?: { seconds: number; tokens: number }
}
export interface MemoryRates {
  activities: number
  top1: number | null
  top3: number | null
}
export interface IndustryTransfer {
  without_memory: MemoryRates
  memory_from_other_industries: MemoryRates
}
export interface MemoryGeneralization {
  learning_curve?: {
    date?: string
    test_activities: number
    contracts: number
    points: (MemoryRates & { contracts_reviewed: number })[]
  }
  // 行业名 → 结果；另有一个 date 键（字符串），所以值的类型写 unknown，页面里按形状挑出行业
  industry_transfer?: Record<string, unknown>
}
// 12/21 报告草稿：三种写作设置在演示研究上的核对结果和花费（scripts/evaluate_report.py --publish）
export interface ReportSetting {
  numbers: number
  flagged: number
  first_pass_clean?: number
  tokens_median: number
  llm_seconds_median?: number
  seconds_median?: number
}
export interface ReportEvaluation {
  date?: string
  study?: string
  model?: string
  runs: number
  settings: Partial<Record<'thinking_on' | 'thinking_off' | 'fast_draft', ReportSetting>>
  current?: 'thinking_on' | 'thinking_off' | 'fast_draft'
}

export interface AiEvaluation {
  model: string | null
  calibration: Calibration | null
  badcases: Badcases | null
  harmonization: Harmonization | null
  run_costs: RunCosts | null
  memory: MemoryGeneralization | null
  report?: ReportEvaluation | null
}
export const getAiEvaluation = () => requestJson<AiEvaluation>('/api/v1/ai-evaluation')
// 12/23 使用指标：从这个系统的审核决定现算（不是评估文件），只有计数（app/usage.py）
export interface UsageGroup {
  rows: number
  kept_first: number
}
export interface Usage {
  decided_rows: number
  studies: number
  waiting_rows: number
  outcomes: { kept_first: number; picked_other: number; searched_or_entered: number; no_suitable: number }
  by_group: { quick: UsageGroup; compare: UsageGroup; careful: UsageGroup }
  decisions: number
  in_batches: number
  reopened: number
  seconds_per_single_row: number | null
  timed_rows: number
}
export const getUsage = () => requestJson<Usage>('/api/v1/ai-evaluation/usage')

// ---- 报告草稿（12/21，11 的 ⑤）：/datapoints/{id}/report ----
// planner 出大纲 → 停下等研究员确认（status=review）→ writer 并行写、checker 核对 → done

export type ReportStatus = 'none' | 'planning' | 'review' | 'writing' | 'stopped' | 'done'

export interface ReportSectionPlan {
  title: string
  brief: string
  sources: string[]
}

export interface ReportSection {
  index: number
  title: string
  text: string
  flags: number[] // 正文里在结果中找不到的数（checker 标出）
  rewritten: boolean // checker 退回过一次
  error: string | null // 这一节没写成的原因
  table?: ReportTable | null // 12/23：writer 附带的小表（表里的数也核对）
}

export interface ReportTable {
  title: string
  columns: string[]
  rows: string[][]
}

// 12/21 editor：所有节写完后读全文，写执行摘要（数字只能来自已核对的各节）+ 给研究员的全文提示（不进 Word）
export interface ReportSummary {
  text: string
  flags: number[]
  rewritten: boolean
  notes: { sections: string[]; note: string }[]
  error: string | null
}

export interface ReportState {
  status: ReportStatus
  planned_by: 'planner' | 'default' | null
  outline: ReportSectionPlan[]
  sections: ReportSection[]
  summary?: ReportSummary | null
  written: number
  error: string | null
  sources: { name: string; description: string }[]
}

const reportUrl = (id: number, tail = '') => `/api/v1/datapoints/${id}/report${tail}`
export const getReport = (id: number) => requestJson<ReportState>(reportUrl(id))
export const startReport = (id: number) => requestJson<ReportState>(reportUrl(id), { method: 'POST' })
export const approveOutline = (id: number, sections: ReportSectionPlan[]) =>
  requestJson<ReportState>(reportUrl(id, '/outline'), { method: 'PUT', body: JSON.stringify({ sections }) })
// instruction：研究员给 writer 的一句要求（可选，12/23）
export const redraftSection = (id: number, index: number, instruction = '') =>
  requestJson<ReportState>(reportUrl(id, `/sections/${index}/redraft`), {
    method: 'POST',
    ...(instruction.trim() ? { body: JSON.stringify({ instruction: instruction.trim() }) } : {}),
  })
export const continueReport = (id: number) => requestJson<ReportState>(reportUrl(id, '/continue'), { method: 'POST' })
export const discardReport = (id: number) => requestJson<ReportState>(reportUrl(id), { method: 'DELETE' })

export async function downloadReport(id: number): Promise<{ blob: Blob; filename: string }> {
  let response: Response
  try {
    response = await fetch(reportUrl(id, '/export'))
  } catch {
    throw new ApiError('network_error', 'Backend not reachable.')
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    noticeSignedOut(response.status, body?.code)
    throw new ApiError(body?.code ?? 'http_error', body?.message ?? `Export failed (HTTP ${response.status}).`)
  }
  const match = /filename="([^"]+)"/.exec(response.headers.get('Content-Disposition') ?? '')
  return { blob: await response.blob(), filename: match?.[1] ?? 'lca_report.docx' }
}

// ---- 减排情景（11 的 ⑦，12/25）：/datapoints/{id}/scenarios ----

export type ScenarioTarget =
  | { kind: 'category'; category: string; activity_ids?: number[] }
  | { kind: 'activities'; activity_ids: number[]; category?: string | null }
export interface ScenarioChange {
  kind: 'reduce' | 'switch'
  percent: number
  factor_id?: number | null
}
export interface ScenarioMeasure {
  target: ScenarioTarget
  change: ScenarioChange
}
export interface ScenarioMeasureResult {
  delta: number // 每功能单位，负数 = 减少
  flows: number
  skipped: Partial<Record<'unit_mismatch' | 'no_value', number>>
}
export interface ScenarioCategoryResult {
  code: string
  name: string
  unit: string
  baseline: number
  scenario: number
  change: number
  share: number | null
  measures: ScenarioMeasureResult[]
}
export interface ScenarioEvaluation {
  results: ScenarioCategoryResult[]
  factors: Record<string, Factor>
  activities: Record<string, string>
}
export interface Scenario extends ScenarioEvaluation {
  id: number
  name: string
  measures: ScenarioMeasure[]
  created_by: string
  updated_at: string | null
}
export interface ScenarioList {
  datapoint_id: number
  targets: { category: string; flows: number }[]
  scenarios: Scenario[]
}

export const getScenarios = (datapointId: number) =>
  requestJson<ScenarioList>(`/api/v1/datapoints/${datapointId}/scenarios`)

export const previewScenario = (datapointId: number, measures: ScenarioMeasure[]) =>
  requestJson<ScenarioEvaluation>(`/api/v1/datapoints/${datapointId}/scenarios/preview`, {
    method: 'POST',
    body: JSON.stringify({ measures }),
  })

export const createScenario = (datapointId: number, name: string, measures: ScenarioMeasure[] = []) =>
  requestJson<Scenario>(`/api/v1/datapoints/${datapointId}/scenarios`, {
    method: 'POST',
    body: JSON.stringify({ name, measures }),
  })

export const updateScenario = (scenarioId: number, change: { name?: string; measures?: ScenarioMeasure[] }) =>
  requestJson<Scenario>(`/api/v1/scenarios/${scenarioId}`, { method: 'PUT', body: JSON.stringify(change) })

export const deleteScenario = (scenarioId: number) =>
  requestJson<null>(`/api/v1/scenarios/${scenarioId}`, { method: 'DELETE' })

// ---- 问答回答的 👍 / 👎 → 问答测试集（12/25）：/ask-feedback ----

export type FeedbackReason = 'wrong_number' | 'wrong_activity' | 'not_answered' | 'other'
export type FeedbackStatus = 'new' | 'added' | 'dismissed'
export interface AskFeedback {
  id: number
  datapoint_id: number
  study: string
  question: string
  answer: string
  tools: string[]
  activity_ids: number[]
  rating: 'up' | 'down'
  reason: FeedbackReason | null
  comment: string | null
  status: FeedbackStatus
  expected_tools: string[] | null
  expected_numbers: number[] | null
  created_by: string
  created_at: string | null
  reviewed_by: string | null
  reviewed_at: string | null
}
export interface AskFeedbackList {
  counts: Record<FeedbackStatus | 'up' | 'down', number>
  tools: string[]
  items: AskFeedback[]
}

export const rateAnswer = (
  datapointId: number,
  body: {
    question: string
    answer: string
    tools: string[]
    activity_ids: number[]
    rating: 'up' | 'down'
    reason?: FeedbackReason | null
    comment?: string | null
  },
) =>
  requestJson<AskFeedback>(`/api/v1/datapoints/${datapointId}/ask/feedback`, {
    method: 'POST',
    body: JSON.stringify(body),
  })

export const getAskFeedback = (status: FeedbackStatus) =>
  requestJson<AskFeedbackList>(`/api/v1/ask-feedback?status=${status}`)

export const addFeedbackToTestSet = (
  id: number,
  body: { question: string; expected_tools: string[]; expected_numbers: number[] },
) => requestJson<AskFeedback>(`/api/v1/ask-feedback/${id}/add`, { method: 'POST', body: JSON.stringify(body) })

export const reviewFeedback = (id: number, action: 'dismiss' | 'reopen') =>
  requestJson<AskFeedback>(`/api/v1/ask-feedback/${id}/${action}`, { method: 'POST' })
