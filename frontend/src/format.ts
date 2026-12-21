// 预览表格用的小工具函数（单独一个文件：组件文件只导出组件，热更新才正常）
import type { Calibration, Cell, DqrDimension, Mapping, MissingReason, NextStep } from './api'

// 列名像 Excel 一样用 A、B、…、Z、AA、AB…，方便研究员对照原文件
export function columnLetter(index: number): string {
  let n = index + 1
  let name = ''
  while (n > 0) {
    const r = (n - 1) % 26
    name = String.fromCharCode(65 + r) + name
    n = Math.floor((n - 1) / 26)
  }
  return name
}

export function formatCell(value: Cell): string {
  if (value === null) return ''
  if (typeof value === 'number' && !Number.isInteger(value)) {
    return String(Number(value.toPrecision(6))) // 0.5399829738397909 → 0.539983
  }
  return String(value)
}

// 结果数值：保留 4 位有效数字；特别大或特别小的用科学计数法（如 2.651e-8）
export function formatNumber(x: number): string {
  if (x === 0) return '0'
  const abs = Math.abs(x)
  if (abs >= 1e-3 && abs < 1e7) {
    return Number(x.toPrecision(4)).toLocaleString('en', { maximumSignificantDigits: 4 })
  }
  return x.toExponential(3)
}

// 12/15 用户：“0.93 – 1.4”像减号、小数位又不一样 → 写成“0.93 to 1.40”：
// 两头用同样的小数位（按较大的那个取 3 位有效数字）；太大太小时退回 formatNumber
export function formatRange(low: number, high: number): string {
  const top = Math.max(Math.abs(low), Math.abs(high))
  if (top === 0) return '0 to 0'
  if (top < 1e-3 || top >= 1e7) return `${formatNumber(low)} to ${formatNumber(high)}`
  const decimals = Math.min(6, Math.max(0, 2 - Math.floor(Math.log10(top))))
  const f = (x: number) => x.toLocaleString('en', { minimumFractionDigits: decimals, maximumFractionDigits: decimals })
  return `${f(low)} to ${f(high)}`
}

// 结果页：一条 flow 没算进总量的原因（和后端 app/lcia.py 的代码一一对应）
export const MISSING_TEXT: Record<MissingReason, string> = {
  not_matched: 'not matched',
  not_reviewed: 'not reviewed',
  no_suitable_factor: 'no suitable factor',
  no_quantity: 'no quantity',
  unit_mismatch: 'unit conversion missing',
  no_value: 'factor has no value for this category',
}

// 指标的短名字（结果页的切换按钮、Dashboard）；其他指标用自己的名字
export const SHORT_NAMES: Record<string, string> = {
  gwp100: 'GWP100',
  ced_total: 'CED',
  recipe_h_water_use: 'Water use',
}

// Dashboard 的“下一步” → 显示的文字和要打开的步骤（App 的步骤：0 Goal & Scope、1 Upload、2 Review、3 Results）
export const NEXT_STEP: Record<NextStep, { text: string; step: number }> = {
  // 10/30：All studies 表里的按钮文字，改短（窗口不宽时最后一列放得下，不被切掉）
  goal_scope: { text: 'Set goal & scope', step: 0 },
  upload: { text: 'Import data', step: 1 },
  match: { text: 'Match factors', step: 2 }, // 12/16 修：匹配已挪到 Match & review 页
  review: { text: 'Review factors', step: 2 },
  results: { text: 'See results', step: 3 },
}


// ---- 10/23 页面改版（照“舒适版”效果图）用到的显示格式 ----

// 类别：后端的 "Electricity (Office)" → 页面显示 "Electricity · Office"（“Employee Commute” 简写为 “Commute”）
export function categoryLabel(c: string | null): string {
  if (!c) return ''
  const m = /^(.*?)\s*\((.*)\)$/.exec(c)
  if (!m) return c
  // 短写：表格和下拉框里放得下（下拉选项里仍是全名）
  const scope = m[2] === 'Employee Commute' ? 'Commute' : m[2] === 'Service related' ? 'Service' : m[2]
  const main = m[1] === 'Materials and equipment' ? 'Materials' : m[1]
  return `${main} · ${scope}`
}

// 地区代码 → 名字（只翻常见的几个，其余照原样）
const GEOGRAPHY: Record<string, string> = { SG: 'Singapore', GLO: 'Global', RoW: 'Rest of world', RER: 'Europe' }
export const geographyLabel = (g: string | null) => (g ? (GEOGRAPHY[g] ?? g) : '')

// 因子来源的短名字
export const sourceLabel = (s: string) => (s.startsWith('Literature') ? 'Literature' : s)

// 因子的一行说明：来源 · 地区 · per 单位（如 “ecoinvent · Singapore · per kWh”）
export function factorLine(f: { source: string; geography: string | null; unit: string }) {
  return [sourceLabel(f.source), geographyLabel(f.geography), `per ${f.unit}`].filter(Boolean).join(' · ')
}

// 活动数量：大的取整加千分位（1,046,990），小的保留 4 位有效数字（0.11、985.5）
export function formatAmount(x: number | null): string {
  if (x === null) return '—'
  const abs = Math.abs(x)
  if (abs >= 1000) return Math.round(x).toLocaleString('en')
  if (abs === 0) return '0'
  if (abs < 1e-3) return x.toExponential(2)
  return String(Number(x.toPrecision(4)))
}

// 结果的单位换算：kg 级的数字太大（512,400 kg）时改用 t（512.4 t），整页用同一个倍数
export function impactScale(unit: string, magnitude: number): { factor: number; unit: string } {
  if (unit.startsWith('kg ') && Math.abs(magnitude) >= 1000) return { factor: 1 / 1000, unit: `t ${unit.slice(3)}` }
  return { factor: 1, unit }
}

// 功能单位的简写：“1 contract” → “contract”（用在 “t CO2-eq / contract”）
export const perUnit = (fu: string | null) => (fu ? fu.replace(/^1\s+/, '') : 'functional unit')

// 指标的长名字（下拉框里 “GWP100 · climate change”）
export const LONG_NAMES: Record<string, string> = {
  gwp100: 'climate change',
  ced_total: 'energy demand',
  recipe_h_water_use: 'water use',
}

// 时间：今天 → “Today 09:31”，昨天 → “Yesterday”，更早 → “21 Oct”
export function whenText(iso: string, now = new Date()): string {
  const t = new Date(iso)
  const day = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
  const diff = Math.round((day(now) - day(t)) / 86_400_000)
  if (diff === 0) return `Today ${t.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })}`
  if (diff === 1) return 'Yesterday'
  return t.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })
}

// 审核：置信度门槛（和后端 app/api/mappings.py 一致）和“一键接受”的条件——
// 待审、有因子、置信度 ≥ 90%、没有别的问题（如单位不同）
export const LOW_CONFIDENCE = 0.9
export const isRoutine = (m: Mapping) =>
  m.status === 'suggested' && m.chosen !== null && (m.confidence ?? 0) >= LOW_CONFIDENCE && m.attention.length === 0

// 12/21 审核分流：待审的建议按置信度分三档（依据：docs/evaluation/calibration.json，DeepSeek 362 条活动）
// - quick（≥ 0.9）：约 95% 和专家一致 → 扫一眼批量接受
// - compare（0.8–0.9）：约 72% 一致；错的时候正确因子常在第 2、3 个建议里 → 并排比较三个建议
// - careful（< 0.8，或没有建议）：约 30% 一致；正确因子常常根本不在建议里 → 搜因子库
// 0.8 是校准里准确率突然掉下去的地方（0.8–0.85 约 78%，0.7–0.8 约 31%）
export const CHECK_CONFIDENCE = 0.8
export type Tier = 'quick' | 'compare' | 'careful'
export function tierOf(m: Mapping): Tier | null {
  if (m.status !== 'suggested') return null
  if (m.chosen === null || m.confidence === null) return 'careful'
  if (m.confidence >= LOW_CONFIDENCE) return 'quick'
  if (m.confidence >= CHECK_CONFIDENCE) return 'compare'
  return 'careful'
}

// 结果的短格式（总览、热点、类别占比）：≥ 1 保留 1 位小数（772.6），≥ 0.01 保留 2 位（0.07），更小的写 <0.01
export function formatImpact(x: number): string {
  const abs = Math.abs(x)
  if (abs === 0) return '0'
  if (abs >= 1) return x.toLocaleString('en', { maximumFractionDigits: 1 })
  if (abs >= 0.01) return x.toFixed(2)
  return x > 0 ? '<0.01' : '>−0.01'
}

// 数据质量（DQR）5 个维度的名字（Reliability 标签和改分抽屉共用）
export const DQR_NAMES: Record<DqrDimension, string> = {
  technological: 'Technological',
  temporal: 'Temporal',
  geographical: 'Geographical',
  completeness: 'Completeness',
  reliability: 'Reliability',
}
export const DQR_SHORT: Record<DqrDimension, string> = {
  technological: 'Tech.',
  temporal: 'Time',
  geographical: 'Geo.',
  completeness: 'Compl.',
  reliability: 'Reliab.',
}

// 变化百分比：+8.2% / −0.2% / ±0%（敏感性）
export const signedPct = (x: number) => {
  const v = Math.round(x * 1000) / 10
  return `${v > 0 ? '+' : v < 0 ? '−' : '±'}${Math.abs(v)}%`
}

// GHG scope 的短名字（活动表里放得下；完整名字在悬停提示和下拉选项里，FR-35）
const SCOPE3_SHORT: Record<string, string> = {
  '1': 'Purchased goods',
  '2': 'Capital goods',
  '3': 'Fuel and energy',
  '4': 'Upstream transport',
  '5': 'Waste',
  '6': 'Business travel',
  '7': 'Commuting',
  '8': 'Upstream leased',
  '9': 'Downstream transport',
  '10': 'Processing of sold',
  '11': 'Use of sold',
  '12': 'End of life of sold',
  '13': 'Downstream leased',
  '14': 'Franchises',
  '15': 'Investments',
}
export function ghgShort(code: string): string {
  if (code === '1') return 'Scope 1 · Direct'
  if (code === '2') return 'Scope 2 · Electricity'
  const n = code.split('.')[1]
  return `Scope 3 · ${n} ${SCOPE3_SHORT[n] ?? ''}`.trim()
}

// 12/15 阶段分摊（StageAllocationFields、Process map、结果页共用）
export const COMPANY_WIDE = /organi[sz]ation|overhead|company|corporate|head office/i
export const BASES = ['man-days', 'revenue (SGD)', 'floor area (m2)', 'headcount'].map((value) => ({ value }))

export function shareText(amount?: number | null, total?: number | null): string | null {
  if (amount == null || !total) return null
  const pct = (amount / total) * 100
  return `${pct >= 1 ? pct.toFixed(1) : Number(pct.toPrecision(2))}%`
}

// 评估里每一档的实际准确率（和 AI evaluation 页同一份结果）；没测过 → null，页面就不写
export function tierAccuracy(cal: Calibration | null): Record<Tier, number | null> {
  const none = { quick: null, compare: null, careful: null }
  if (!cal) return none
  const pooled = (keep: (lo: number, hi: number) => boolean) => {
    const bins = cal.bins.filter((b) => keep(b.range[0], b.range[1]))
    const n = bins.reduce((a, b) => a + b.n, 0)
    return n ? bins.reduce((a, b) => a + b.accuracy * b.n, 0) / n : null
  }
  return {
    quick: cal.thresholds.find((t) => t.threshold === LOW_CONFIDENCE)?.accuracy ?? pooled((lo) => lo >= LOW_CONFIDENCE),
    compare: pooled((lo, hi) => lo >= CHECK_CONFIDENCE && hi <= LOW_CONFIDENCE + 1e-9),
    careful: pooled((_, hi) => hi <= CHECK_CONFIDENCE + 1e-9),
  }
}
