import { C } from './theme'

// 全站统一的状态写法：一个小圆点 + 一句话（代替彩色胶囊标签）。
// tone 只有四种含义：done 已完成（绿）、attention 需要注意（琥珀）、error 出错（红）、idle 还没开始 / 中性（灰）
export type Tone = 'done' | 'attention' | 'error' | 'idle'

const COLOR: Record<Tone, string> = { done: C.leaf, attention: C.amber, error: C.red, idle: C.muted }

export default function Status({
  tone,
  children,
  size = 13,
  weight = 600,
  hollow = false,
}: {
  tone: Tone
  children?: React.ReactNode
  size?: number
  weight?: number
  hollow?: boolean
}) {
  const color = COLOR[tone]
  return (
    <span
      style={{
        display: 'inline-flex',
        // 12/16 修：以前不换行，审核页 “Low confidence · Unit differs” 盖住了右边的 Other options →
        // 放不下就换行；圆点对齐第一行
        alignItems: 'flex-start',
        maxWidth: '100%',
        gap: 6,
        fontSize: size,
        fontWeight: weight,
        color,
        lineHeight: 1.4,
      }}
    >
      <span
        aria-hidden
        style={{
          marginTop: Math.round((size * 1.4 - 7) / 2),
          width: 7,
          height: 7,
          borderRadius: '50%',
          flex: 'none',
          background: hollow ? 'transparent' : color,
          boxShadow: hollow ? `inset 0 0 0 1.5px ${color}` : undefined,
        }}
      />
      {children}
    </span>
  )
}
