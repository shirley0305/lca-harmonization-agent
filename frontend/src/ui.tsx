import { Button } from 'antd'
import Icon, { type IconName } from './Icon'
import { C, CARD, FONT_DISPLAY, FONT_MONO, NUM } from './theme'

// 页面上反复用到的几个小组件（10/23 照“舒适版”效果图）：页头、白色卡片、类型小标签、图标方块、
// 浅灰提示条、“Continue to …”主按钮。颜色和尺寸都取自 theme.ts。

// 页头：大标题 + 一句说明，右边放这一页的操作按钮
export function PageHeader({
  title,
  subtitle,
  actions,
}: {
  title: string
  subtitle?: React.ReactNode
  actions?: React.ReactNode
}) {
  return (
    <header style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end', gap: 24, marginBottom: 22 }}>
      <div style={{ minWidth: 0 }}>
        <h1
          style={{
            fontFamily: FONT_DISPLAY,
            fontSize: 32,
            fontWeight: 600,
            letterSpacing: -0.5,
            lineHeight: 1.15,
            color: C.ink,
            margin: 0,
          }}
        >
          {title}
        </h1>
        {subtitle && <p style={{ margin: '6px 0 0', color: C.soft, fontSize: 15 }}>{subtitle}</p>}
      </div>
      {actions && <div style={{ display: 'flex', gap: 10, alignItems: 'center', flex: 'none' }}>{actions}</div>}
    </header>
  )
}

// 白色卡片；有 title 时上面一行是标题（右边可以放 extra），下面是内容
export function Card({
  title,
  extra,
  children,
  padding = '18px 24px 22px',
  style,
  ariaLabel,
}: {
  title?: React.ReactNode
  extra?: React.ReactNode
  children?: React.ReactNode
  padding?: string | number
  style?: React.CSSProperties
  ariaLabel?: string
}) {
  return (
    <section aria-label={ariaLabel} style={{ ...CARD, ...style }}>
      {(title || extra) && (
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: 16,
            padding: '20px 24px 0',
          }}
        >
          {title && (
            <h2 style={{ fontFamily: FONT_DISPLAY, fontSize: 19, fontWeight: 600, letterSpacing: -0.2, margin: 0, color: C.ink }}>
              {title}
            </h2>
          )}
          {extra}
        </div>
      )}
      <div style={{ padding }}>{children}</div>
    </section>
  )
}

// 小标题（卡片里的一节，如 “Suggested factor”）
export function SectionLabel({ children, style }: { children: React.ReactNode; style?: React.CSSProperties }) {
  return <div style={{ fontWeight: 600, color: C.soft, fontSize: 13.5, margin: '0 0 10px', ...style }}>{children}</div>
}

// 类型小标签：输入（绿）、输出（蓝）、中间流（琥珀）、灰（阶段、类别）、EF
type BadgeKind = 'input' | 'output' | 'intermediate' | 'grey' | 'ef'
const BADGE: Record<BadgeKind, { bg: string; fg: string }> = {
  input: { bg: C.leafTint, fg: C.leaf },
  output: { bg: C.outTint, fg: C.outBlue },
  intermediate: { bg: C.amberTint, fg: C.amber },
  grey: { bg: C.lineSoft, fg: C.soft },
  ef: { bg: C.leafTint, fg: C.leaf },
}

export function Badge({ kind, children, icon }: { kind: BadgeKind; children: React.ReactNode; icon?: IconName }) {
  const c = BADGE[kind]
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 5,
        height: 24,
        padding: '0 9px',
        borderRadius: 7,
        fontSize: 12,
        fontWeight: 600,
        background: c.bg,
        color: c.fg,
        whiteSpace: 'nowrap',
      }}
    >
      {icon && <Icon name={icon} size={13} stroke={2.2} />}
      {children}
    </span>
  )
}

// 一条 flow 的类型标签（Input / Output / Intermediate）
export function FlowTypeBadge({ type }: { type: string | null }) {
  if (type === 'input') return <Badge kind="input" icon="input">Input</Badge>
  if (type === 'output') return <Badge kind="output" icon="output">Output</Badge>
  if (type === 'intermediate') return <Badge kind="intermediate">Intermediate</Badge>
  return null
}

// 图标方块（卡片左边的浅绿底图标）
export function IconBox({ name, size = 44, tone = 'leaf' }: { name: IconName; size?: number; tone?: 'leaf' | 'grey' }) {
  return (
    <span
      style={{
        width: size,
        height: size,
        borderRadius: Math.round(size * 0.28),
        background: tone === 'leaf' ? C.leafTint : C.page,
        color: tone === 'leaf' ? C.leaf : C.soft,
        display: 'grid',
        placeItems: 'center',
        flex: 'none',
      }}
    >
      <Icon name={name} size={Math.round(size * 0.48)} />
    </span>
  )
}

// 浅灰底提示条，开头一个小琥珀图标（不用整条琥珀色，免得跳出来）
export function CalmNote({ children, style }: { children: React.ReactNode; style?: React.CSSProperties }) {
  return (
    <div
      role="note"
      style={{
        display: 'flex',
        gap: 10,
        alignItems: 'center',
        background: C.canvas,
        borderRadius: 10,
        padding: '11px 14px',
        color: C.soft,
        ...style,
      }}
    >
      <span style={{ color: C.amber, display: 'flex' }}>
        <Icon name="info" size={17} />
      </span>
      <div style={{ minWidth: 0 }}>{children}</div>
    </div>
  )
}

// 主操作按钮：“Continue to Review →”
export function ContinueButton({ label, onClick, disabled }: { label: string; onClick: () => void; disabled?: boolean }) {
  return (
    <Button type="primary" onClick={onClick} disabled={disabled} icon={<Icon name="arrow" size={17} />} iconPlacement="end">
      {label}
    </Button>
  )
}

// 文字链接 + 小箭头（“Edit →”、“Resolve in Review →”）
export function ArrowLink({ children, onClick }: { children: React.ReactNode; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 6,
        border: 0,
        padding: 0,
        background: 'transparent',
        color: C.leaf,
        fontWeight: 500,
        fontSize: 14,
        whiteSpace: 'nowrap',
        cursor: 'pointer',
        font: 'inherit',
      }}
    >
      {children}
      <Icon name="arrow" size={14} />
    </button>
  )
}

// 细横条（占比、进度）
export function Bar({ share, color = C.leafSoft, height = 10 }: { share: number; color?: string; height?: number }) {
  return (
    <span style={{ display: 'block', height, borderRadius: height / 2, background: C.lineSoft, overflow: 'hidden' }}>
      <span
        style={{
          display: 'block',
          height: '100%',
          width: `${Math.max(Math.min(share, 1), 0) * 100}%`,
          minWidth: share > 0 ? 4 : 0,
          background: color,
          borderRadius: height / 2,
        }}
      />
    </span>
  )
}

// 等宽数字
export function Mono({ children, muted, style }: { children: React.ReactNode; muted?: boolean; style?: React.CSSProperties }) {
  return (
    <span style={{ fontFamily: FONT_MONO, fontSize: 13.5, color: muted ? C.muted : undefined, ...NUM, ...style }}>
      {children}
    </span>
  )
}
