import { useEffect, useState } from 'react'
import { Alert, Button, Drawer, Input, InputNumber, Popover, Space, Spin, Typography, message } from 'antd'
import {
  ApiError,
  changeParameter,
  getDerivation,
  type Activity,
  type Derivation,
  type DerivationStep,
  type ParameterKind,
} from './api'
import { formatAmount, formatCell } from './format'
import { C } from './theme'
import { Mono } from './ui'
import { useCanEdit } from './user'

// 第 6 项（11/2 照用户确认的效果图）：活动表数量旁的 ƒx → 右侧抽屉 “How this quantity was worked out”。
// 上面：现在的数量（改过参数时旁边划掉文件里的值）、用参数名写的公式、各来源的条数；
// 下面：用到的每个参数，按表里的顺序：公司提供绿点、假设琥珀点、文献 / 没写来源灰点，算出来的格子缩进灰字。
// 研究员可以改手填的参数（必须写理由），同一个文件里用到它的活动一起按原公式重算；Reset 改回文件里的值。
// 后端见 backend/app/api/derivation.py。

const KIND: Record<ParameterKind, { label: string; color: string }> = {
  company: { label: 'Company', color: C.leaf },
  assumption: { label: 'Assumption', color: C.amber },
  reference: { label: 'Reference', color: C.faint },
  not_stated: { label: 'No source', color: C.faint },
  calculated: { label: 'Calculated', color: C.muted },
  other_sheet: { label: 'Other sheet', color: C.faint },
}

function Dot({ color }: { color: string }) {
  return <span aria-hidden style={{ width: 7, height: 7, borderRadius: 4, background: color, flex: 'none' }} />
}

function KindLabel({ kind }: { kind: ParameterKind }) {
  const k = KIND[kind]
  if (kind === 'calculated') return <span style={{ color: C.muted, fontSize: 12.5 }}>Calculated</span>
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, color: k.color === C.faint ? C.soft : k.color, fontSize: 12.5, fontWeight: 500, whiteSpace: 'nowrap' }}>
      <Dot color={k.color} />
      {k.label}
    </span>
  )
}

// Change / Reset：小号文字链接（比按钮安静，列里排得整齐）
function LinkButton({ children, onClick }: { children: React.ReactNode; onClick?: () => void }) {
  return (
    <Button type="link" size="small" onClick={onClick} style={{ padding: 0, height: 'auto', fontSize: 12.5 }}>
      {children}
    </Button>
  )
}

const value = (v: number | null, text: string | null) => (text ?? (v === null ? '—' : formatAmount(v)))

// Change：小框里填新值和理由
function ChangeButton({ step, onSave }: { step: DerivationStep; onSave: (v: number, note: string) => Promise<boolean> }) {
  const [open, setOpen] = useState(false)
  const [v, setV] = useState<number | null>(step.value)
  const [note, setNote] = useState('')
  const [saving, setSaving] = useState(false)
  const save = async () => {
    if (v === null) return
    setSaving(true)
    const ok = await onSave(v, note.trim())
    setSaving(false)
    if (ok) {
      setOpen(false)
      setNote('')
    }
  }
  const content = (
    <Space orientation="vertical" style={{ width: 300 }}>
      <InputNumber
        aria-label="New value"
        style={{ width: '100%' }}
        value={v}
        onChange={(x) => setV(typeof x === 'number' ? x : null)}
        suffix={step.unit || undefined}
      />
      <Input.TextArea
        aria-label="Why it changes"
        autoSize={{ minRows: 2, maxRows: 4 }}
        maxLength={500}
        value={note}
        onChange={(e) => setNote(e.target.value)}
        placeholder="e.g. The company confirmed 20 hours"
      />
      <Typography.Text type="secondary" style={{ fontSize: 12.5 }}>
        Every activity in this file that uses this value is recalculated.
      </Typography.Text>
      <Space>
        <Button type="primary" size="small" disabled={v === null || !note.trim()} loading={saving} onClick={save}>
          Save
        </Button>
        <Button size="small" onClick={() => setOpen(false)}>
          Cancel
        </Button>
      </Space>
    </Space>
  )
  return (
    <Popover trigger="click" open={open} onOpenChange={setOpen} title={`Change ${step.label}`} content={content}>
      {/* 直接用 antd Button（Popover 要拿到按钮的 ref 才能定位） */}
      <Button type="link" size="small" style={{ padding: 0, height: 'auto', fontSize: 12.5 }}>
        Change
      </Button>
    </Popover>
  )
}

// 参数表的列：参数 | 数值 | 单位 | 来源（+ Change / Reset）。表头和每一行用同一套列宽，上下对齐
const COLUMNS = 'minmax(0, 1fr) 96px 64px 104px'

function ListHeader() {
  return (
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: COLUMNS,
        gap: 12,
        padding: '8px 0',
        borderBottom: `1px solid ${C.line}`,
        color: C.muted,
        fontSize: 12.5,
        fontWeight: 600,
      }}
    >
      <span>Parameter</span>
      <span style={{ textAlign: 'right' }}>Value</span>
      <span>Unit</span>
      <span>Source</span>
    </div>
  )
}

function StepRow({
  step,
  canEdit,
  onChange,
}: {
  step: DerivationStep
  canEdit: boolean
  onChange: (step: DerivationStep, v: number | null, note: string) => Promise<boolean>
}) {
  const calculated = step.formula !== null
  const when = step.changed_at ? new Date(step.changed_at).toLocaleDateString(undefined, { day: 'numeric', month: 'short' }) : ''
  // 第二行：手填的参数写来源和备注；算出来的写公式
  const second = calculated ? (step.expression ? `= ${step.expression}` : '') : [step.source, step.note].filter(Boolean).join(' · ')
  return (
    <div
      data-testid={`step-${step.cell}`}
      style={{
        display: 'grid',
        gridTemplateColumns: COLUMNS,
        gap: 12,
        padding: '11px 8px',
        margin: '0 -8px',
        borderBottom: `1px solid ${C.lineSoft}`,
        background: step.changed ? C.leafTint : undefined,
        alignItems: 'start',
      }}
    >
      {/* 参数名 + 第二行；算出来的格子左边一条细线，表示它由上面的参数推出来 */}
      <div style={{ minWidth: 0, paddingLeft: calculated ? 12 : 0, borderLeft: calculated ? `2px solid ${C.line}` : undefined }}>
        <Typography.Text
          style={{ display: 'block', fontWeight: calculated ? 400 : 500, color: calculated ? C.soft : C.ink }}
          ellipsis={{ tooltip: step.label }}
        >
          {step.label}
        </Typography.Text>
        {second && (
          <Typography.Text
            type="secondary"
            style={{ display: 'block', fontSize: 12.5, marginTop: 2 }}
            ellipsis={{ tooltip: second }}
          >
            {second}
          </Typography.Text>
        )}
        {step.changed && step.change_note && (
          <div style={{ fontSize: 12.5, color: C.soft, marginTop: 2 }}>
            Changed: “{step.change_note}” — {[step.changed_by, when].filter(Boolean).join(', ')}
          </div>
        )}
      </div>
      <div style={{ textAlign: 'right', lineHeight: 1.6 }}>
        <Mono>{value(step.value, step.text)}</Mono>
        {step.changed && (
          <div>
            <Mono muted style={{ textDecoration: 'line-through', fontSize: 12 }}>
              {value(step.original, null)}
            </Mono>
          </div>
        )}
      </div>
      <Typography.Text type="secondary" style={{ fontSize: 13, lineHeight: 1.75 }} ellipsis={{ tooltip: step.unit }}>
        {step.unit}
      </Typography.Text>
      <div style={{ lineHeight: 1.75 }}>
        <KindLabel kind={step.kind} />
        {canEdit && step.editable && (
          <div>
            {step.changed ? (
              <LinkButton onClick={() => onChange(step, null, 'Back to the value in the file')}>Reset</LinkButton>
            ) : (
              <ChangeButton step={step} onSave={(v, note) => onChange(step, v, note)} />
            )}
          </div>
        )}
      </div>
    </div>
  )
}

export default function DerivationDrawer({
  activity,
  onClose,
  onChanged,
}: {
  activity: Activity
  onClose: () => void
  onChanged?: () => void // 改了参数：活动的数量变了，页面要重新读
}) {
  const canEdit = useCanEdit()
  const [d, setD] = useState<Derivation | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [toast, toastHolder] = message.useMessage()

  useEffect(() => {
    // 换一条活动时父组件用 key 重新建这个抽屉，状态从头开始
    let active = true
    getDerivation(activity.id)
      .then((x) => active && setD(x))
      .catch((e) => active && setError(e instanceof ApiError ? e.message : 'Could not load how this quantity was worked out.'))
    return () => {
      active = false
    }
  }, [activity.id])

  async function change(step: DerivationStep, v: number | null, note: string): Promise<boolean> {
    try {
      const r = await changeParameter(activity.id, step.cell, v, note)
      setD(r.derivation)
      const others = r.changed.filter((c) => c.activity_id !== activity.id).map((c) => c.name)
      toast.success(
        `Recalculated ${r.changed.length} ${r.changed.length === 1 ? 'activity' : 'activities'}` +
          (others.length ? ` (also: ${others.join(', ')})` : ''),
        3,
      )
      onChanged?.()
      return true
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : 'Could not change the value.', 4)
      return false
    }
  }

  const inputs = d?.steps.filter((s) => s.formula === null) ?? []
  const count = (kinds: ParameterKind[]) => inputs.filter((s) => kinds.includes(s.kind)).length
  const changed = d && d.quantity !== null && d.original_quantity !== null && Math.abs(d.quantity - d.original_quantity) > 1e-12

  return (
    <Drawer
      open
      onClose={onClose}
      size={620}
      title={
        <div>
          <div>How this quantity was worked out</div>
          <div style={{ fontSize: 13, fontWeight: 400, color: C.muted, marginTop: 4 }}>
            {[activity.name, activity.stage, d?.cell && d.sheet ? `cell ${d.cell} of “${d.sheet}”` : null].filter(Boolean).join(' · ')}
          </div>
        </div>
      }
    >
      {toastHolder}
      {error && <Alert type="error" showIcon title={error} />}
      {!d && !error && <Spin />}
      {d && !d.available && <Alert type="info" showIcon title={d.reason} />}
      {d && d.available && (
        <>
          <div style={{ display: 'flex', alignItems: 'baseline', gap: 10, margin: '0 0 12px' }}>
            <span style={{ fontSize: 30, fontWeight: 600, color: C.ink }}>{formatAmount(d.quantity)}</span>
            <span style={{ color: C.soft }}>{d.unit}</span>
            {changed && (
              <span style={{ color: C.muted, textDecoration: 'line-through', fontSize: 13 }}>
                {formatCell(d.original_quantity)} in the file
              </span>
            )}
          </div>
          <div style={{ background: C.canvas, borderRadius: 10, padding: '12px 14px', color: C.soft, lineHeight: 1.55 }}>
            <div style={{ color: C.muted, fontSize: 12.5, marginBottom: 4 }}>Quantity =</div>
            {d.expression ?? 'Typed into the file directly (no formula).'}
          </div>
          {inputs.length > 0 && (
            <div style={{ display: 'flex', gap: 18, margin: '18px 0 6px', fontSize: 13, color: C.soft, flexWrap: 'wrap' }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                <Dot color={C.leaf} />
                Company · {count(['company'])}
              </span>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                <Dot color={C.amber} />
                Assumption · {count(['assumption'])}
              </span>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                <Dot color={C.faint} />
                Reference / no source · {count(['reference', 'not_stated', 'other_sheet'])}
              </span>
            </div>
          )}
          <div>
            {d.steps.length > 0 && <ListHeader />}
            {d.steps.map((s) => (
              <StepRow key={s.cell} step={s} canEdit={canEdit} onChange={change} />
            ))}
          </div>
          {canEdit && inputs.some((s) => s.editable) && (
            <Typography.Paragraph type="secondary" style={{ fontSize: 13, marginTop: 16 }}>
              Changing a value recalculates every activity in this file that uses it. Each change needs a short note and is
              kept in the audit log; importing the file again goes back to the values in the file.
            </Typography.Paragraph>
          )}
        </>
      )}
    </Drawer>
  )
}
