import { cloneElement } from 'react'
import { Button, Empty, Tooltip } from 'antd'
import Icon, { type IconName } from './Icon'
import { C, CARD, FONT_BODY, FONT_DISPLAY, FONT_MONO, NUM } from './theme'
import { REVIEWER_CANNOT, useCanEdit } from './user'

// 页面上反复用到的几个小组件（10/23 照“舒适版”效果图）：页头、白色卡片、类型小标签、图标方块、
// 浅灰提示条、“Continue to …”主按钮。颜色和尺寸都取自 theme.ts。

// 标题字体 Outfit 的 “&” 是右下角开口的写法，看起来像缺了一块（10/30 用户反馈）→ 标题里的 & 单独用正文字体 Inter
export function Amp({ children }: { children: React.ReactNode }) {
  if (typeof children !== 'string' || !children.includes('&')) return <>{children}</>
  return (
    <>
      {children.split('&').flatMap((part, i) =>
        i === 0 ? [part] : [<span key={i} style={{ fontFamily: FONT_BODY }}>&amp;</span>, part],
      )}
    </>
  )
}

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
    // 11/18：窗口窄时（如开着开发者工具）右边的按钮换到下一行，说明文字不再被挤成一个词一行
    <header style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'flex-end', gap: '12px 24px', marginBottom: 22 }}>
      <div style={{ minWidth: 0, flex: '1 1 320px' }}>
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
          <Amp>{title}</Amp>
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
            flexWrap: 'wrap', // 放不下时右边的控件（如结果页的分析标签）换到标题下面，不超出卡片
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: '12px 16px',
            padding: '20px 24px 0',
          }}
        >
          {title && (
            <h2 style={{ fontFamily: FONT_DISPLAY, fontSize: 19, fontWeight: 600, letterSpacing: -0.2, margin: 0, color: C.ink }}>
              <Amp>{title}</Amp>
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
// 12/15：可选的 onClose = 右边一个 ×（看过、确认过的提示可以关掉）
export function CalmNote({
  children,
  style,
  onClose,
}: {
  children: React.ReactNode
  style?: React.CSSProperties
  onClose?: () => void
}) {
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
      <div style={{ minWidth: 0, flex: 1 }}>{children}</div>
      {onClose && (
        <Button
          type="text"
          size="small"
          aria-label="Dismiss"
          onClick={onClose}
          icon={<Icon name="close" size={14} />}
          style={{ color: C.muted }}
        />
      )}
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

// 文字链接 + 小箭头（“Edit →”、“Resolve in Match & review →”）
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
        // 跟随外面文字的字体（以前写成 font: 'inherit' 会和 fontWeight 冲突，React 有警告）
        fontFamily: 'inherit',
        fontSize: 'inherit',
        fontWeight: 'inherit',
        // 12/16 修：Review 改名 Match & review 后链接变长，窗口不全屏时不换行就超出卡片 → 允许换行，箭头不单独掉到下一行
        maxWidth: '100%',
        textAlign: 'left',
        cursor: 'pointer',
      }}
    >
      <span style={{ minWidth: 0 }}>{children}</span>
      <span style={{ flex: 'none', display: 'flex' }}>
        <Icon name="arrow" size={14} />
      </span>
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

// Inventory 顶部三张步骤卡片（Data / Classify / Match factors）共用：图标 + 名字 + 状态，右边按钮，一行。
// 10/26 修“挤”（用户选“保持原样，只修挤”）：三张用同一个组件、宽度一样，所以一起变；卡片本身变窄时
// 先藏起图标给文字和按钮让位，再窄才让按钮换到下一行——不再把文字挤成一词一行
// 宽度按最长的一张（“73 of 73 classified” + Run again）量出来：放不下图标 → 藏图标；连按钮都放不下 → 按钮换到下一行
const STEP_CARD_CSS = `
.step-card { container-type: inline-size; }
.step-card .step-icon { display: flex; }
.step-card .step-row { display: flex; align-items: center; gap: 16px; }
@container (max-width: 308px) { .step-card .step-icon { display: none; } }
@container (max-width: 240px) {
  .step-card .step-row { flex-direction: column; align-items: stretch; gap: 10px; }
  .step-card .step-actions { justify-content: flex-end; }
}
`
export function StepCard({
  icon,
  title,
  status,
  actions,
  footer,
}: {
  icon: IconName
  title: string
  status: React.ReactNode
  actions: React.ReactNode
  footer?: React.ReactNode
}) {
  const ellipsis: React.CSSProperties = { whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }
  return (
    <Card padding="18px 22px" ariaLabel={title} style={{ minWidth: 0 }}>
      <style>{STEP_CARD_CSS}</style>
      <div className="step-card">
        <div className="step-row">
          <span className="step-icon">
            <IconBox name={icon} />
          </span>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div title={title} style={{ fontWeight: 600, ...ellipsis }}>{title}</div>
            <div title={typeof status === 'string' ? status : undefined} style={{ color: C.muted, fontSize: 13.5, ...ellipsis }}>
              {status}
            </div>
          </div>
          <div className="step-actions" style={{ display: 'flex', gap: 8, flex: 'none' }}>
            {actions}
          </div>
        </div>
        {footer}
      </div>
    </Card>
  )
}

// 还没选研究时各页面共用的提示（10/28 修：以前各页写法不一样、位置也不一样）
const NO_STUDY_TEXT = 'Create a project and a datapoint in the side bar (open the study card at the top) to start.'
export function NoStudy() {
  return <Empty style={{ margin: '64px 0' }} description={NO_STUDY_TEXT} />
}

// 只有研究员和管理员能用的按钮（导入、运行 Agent、保存 Goal & Scope、新建）：
// 审核人看到的是灰掉的按钮，鼠标放上去说明原因（10/31 登录；后端也会拒绝，见 app/auth.py）
export function EditorOnly({ children }: { children: React.ReactElement<{ disabled?: boolean }> }) {
  const canEdit = useCanEdit()
  if (canEdit) return children
  return (
    <Tooltip title={REVIEWER_CANNOT}>
      <span style={{ display: 'inline-flex' }}>{cloneElement(children, { disabled: true })}</span>
    </Tooltip>
  )
}
