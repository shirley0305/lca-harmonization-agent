// 预览表格用的小工具函数（单独一个文件：组件文件只导出组件，热更新才正常）
import type { Cell } from './api'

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
