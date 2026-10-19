// 预览表格用的小工具函数（单独一个文件：组件文件只导出组件，热更新才正常）
import type { Cell, MissingReason, NextStep } from './api'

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
  goal_scope: { text: 'Define the goal and scope', step: 0 },
  upload: { text: 'Import activity data', step: 1 },
  match: { text: 'Match emission factors', step: 1 },
  review: { text: 'Review factors', step: 2 },
  results: { text: 'Results ready', step: 3 },
}

