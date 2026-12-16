import { describe, expect, it } from 'vitest'
import { formatRange, shareText } from './format'

// 12/15：95% 范围写成 “a to b”，两头同样的小数位（不像减号）
describe('formatRange', () => {
  it('uses "to" and the same decimals at both ends', () => {
    expect(formatRange(0.9345, 1.4)).toBe('0.93 to 1.40')
    expect(formatRange(34.6, 47.9)).toBe('34.6 to 47.9')
    expect(formatRange(780.2, 1290.6)).toBe('780 to 1,291')
  })
  it('falls back to scientific notation for very small numbers', () => {
    expect(formatRange(1e-5, 2e-5)).toBe('1.000e-5 to 2.000e-5')
  })
})

describe('shareText', () => {
  it('shows small shares with enough digits', () => {
    expect(shareText(216, 259000)).toBe('0.083%') // 演示文件 demo_contract.xlsx 的虚构人日
    expect(shareText(25, 1000)).toBe('2.5%')
  })
})
