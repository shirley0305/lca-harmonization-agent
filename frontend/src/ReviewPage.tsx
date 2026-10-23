import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Alert, Button, Empty, Input, InputNumber, Popconfirm, Popover, Segmented, Space, Tooltip, Typography, message } from 'antd'
import {
  confirmMappings,
  listActivities,
  listMappings,
  removeConversion,
  reviewMapping,
  searchFactors,
  setConversion,
  type Activity,
  type Attention,
  type Datapoint,
  type Factor,
  type Mapping,
  type ReviewAction,
} from './api'
import { categoryLabel, factorLine, formatAmount, formatCell, isRoutine, LOW_CONFIDENCE } from './format'
import Icon from './Icon'
import type { Go } from './pages'
import Status, { type Tone } from './Status'
import { C, FONT_DISPLAY } from './theme'
import { Badge, CalmNote, Card, ContinueButton, FlowTypeBadge, Mono, PageHeader, SectionLabel } from './ui'

// ③ 审核页（#9，Detailed Design 第 4 节第 2 页；10/23 照“舒适版”效果图）：左右两张卡片——
// 左边活动清单（状态、置信度，需要注意的排最前）；右边选中那条：Agent 建议的因子（理由、置信度、单位换算）、
// 接受 / 换一个 / 没有合适因子、Agent 的其他建议、搜索因子库。做完一条自动跳到下一条待审的。
// 页头：进度、一键接受“置信度 ≥ 90% 且没有其他问题”的建议（批量确认，FR-11）、去结果页。
// 每个操作后端都写审计日志（顶栏铃铛 → View all 可以看全部）。

const ATTENTION_TEXT: Record<Attention, string> = {
  no_suggestion: 'The request failed: choose a factor below or run the matching again.',
  no_suitable_factor: 'The agent found no suitable factor: confirm it or search the library.',
  low_confidence: `Confidence is below ${LOW_CONFIDENCE * 100}%: check the factor before accepting.`,
  unit_mismatch: 'The factor uses a different unit: add a conversion.',
}

// 左栏每条下面的一行短状态
const ATTENTION_SHORT: Record<Attention, string> = {
  no_suggestion: 'Request failed',
  no_suitable_factor: 'No suitable factor',
  low_confidence: 'Low confidence',
  unit_mismatch: 'Unit differs',
}

const canAccept = (m: Mapping) => m.chosen !== null || m.no_suitable_factor
const unitOf = (a?: Activity) => a?.std_unit ?? a?.unit ?? null
const percent = (x: number) => `${Math.round(x * 100)}%`

function status(m: Mapping): { tone: Tone; text: string } {
  if (m.status === 'approved') {
    return m.attention.includes('unit_mismatch')
      ? { tone: 'attention', text: 'Accepted · unit differs' }
      : { tone: 'done', text: 'Accepted' }
  }
  if (m.status === 'rejected') return { tone: 'idle', text: 'No factor (confirmed)' }
  if (m.attention.length > 0) return { tone: 'attention', text: m.attention.map((r) => ATTENTION_SHORT[r]).join(' · ') }
  return { tone: 'idle', text: 'To review' }
}

// 研究员填换算：1 活动单位 = ? 因子单位，加上来源或假设（必填，导出时可追溯）
function ConversionEditor({
  m,
  label,
  onSave,
  onRemove,
}: {
  m: Mapping
  label: string
  onSave: (m: Mapping, factor: number, source: string) => Promise<boolean>
  onRemove: (m: Mapping) => Promise<boolean>
}) {
  const [open, setOpen] = useState(false)
  const [factor, setFactor] = useState<number | null>(m.conversion?.factor ?? null)
  const [source, setSource] = useState(m.conversion?.source ?? '')
  const [saving, setSaving] = useState(false)
  const run = async (task: () => Promise<boolean>) => {
    setSaving(true)
    const ok = await task()
    setSaving(false)
    if (ok) setOpen(false)
  }
  const content = (
    <Space orientation="vertical" style={{ width: 300 }}>
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        {m.unit} and {m.chosen?.unit} measure different things, so the factor depends on the material or an
        assumption (for example a density or a heating value).
      </Typography.Text>
      <Space>
        <span>1 {m.unit} =</span>
        <InputNumber
          aria-label="Conversion factor"
          min={0}
          value={factor}
          onChange={(v) => setFactor(typeof v === 'number' ? v : null)}
          style={{ width: 120 }}
        />
        <span>{m.chosen?.unit}</span>
      </Space>
      <Input.TextArea
        aria-label="Source or assumption"
        placeholder="Source or assumption, e.g. a datasheet or a reference value"
        autoSize={{ minRows: 2, maxRows: 4 }}
        value={source}
        onChange={(e) => setSource(e.target.value)}
      />
      <Space>
        <Button
          type="primary"
          size="small"
          loading={saving}
          disabled={!factor || factor <= 0 || source.trim().length < 3}
          onClick={() => run(() => onSave(m, factor as number, source.trim()))}
        >
          Save
        </Button>
        {m.conversion && !m.conversion.automatic && (
          <Button size="small" danger disabled={saving} onClick={() => run(() => onRemove(m))}>
            Remove
          </Button>
        )}
      </Space>
    </Space>
  )
  return (
    <Popover
      trigger="click"
      open={open}
      onOpenChange={setOpen}
      title={`Convert ${m.unit} to ${m.chosen?.unit}`}
      content={content}
    >
      <Button size="small" type="link" style={{ padding: 0, height: 'auto' }}>
        {label}
      </Button>
    </Popover>
  )
}

// 单位换算一行：相同 → 1 kWh → 1 kWh；同一种量 → 按定义自动换算；不同的量 → 研究员填的换算，或提示去填
function UnitRow({
  m,
  onSave,
  onRemove,
}: {
  m: Mapping
  onSave: (m: Mapping, factor: number, source: string) => Promise<boolean>
  onRemove: (m: Mapping) => Promise<boolean>
}) {
  if (!m.chosen) return null
  const label = <span style={{ color: C.muted, fontSize: 13.5, minWidth: 110 }}>Unit conversion</span>
  const converted =
    m.converted_quantity !== null && m.unit !== m.chosen.unit ? (
      <span style={{ color: C.muted, fontSize: 13 }}>
        = {formatCell(m.converted_quantity)} {m.chosen.unit}
      </span>
    ) : null
  let body: React.ReactNode
  if (m.unit === m.chosen.unit) {
    body = <Mono>{`1 ${m.unit} → 1 ${m.unit}`}</Mono>
  } else if (m.conversion) {
    const c = m.conversion
    body = (
      <>
        <Tooltip title={c.source}>
          <span>
            <Mono>{`1 ${c.from_unit} → ${formatCell(c.factor)} ${c.to_unit}`}</Mono>
          </span>
        </Tooltip>
        {converted}
        {c.automatic ? (
          <span style={{ color: C.muted, fontSize: 13 }}>by unit definition</span>
        ) : (
          <ConversionEditor m={m} label="Edit conversion" onSave={onSave} onRemove={onRemove} />
        )}
      </>
    )
  } else {
    body = (
      <>
        <Status tone="attention" weight={500}>
          {m.unit ?? '?'} → {m.chosen.unit}: add a conversion
        </Status>
        <ConversionEditor m={m} label="Add conversion" onSave={onSave} onRemove={onRemove} />
      </>
    )
  }
  return (
    <div
      style={{
        display: 'flex',
        gap: 14,
        alignItems: 'center',
        flexWrap: 'wrap',
        marginTop: 16,
        paddingTop: 14,
        borderTop: `1px solid ${C.lineSoft}`,
      }}
    >
      {label}
      {body}
    </div>
  )
}

// 一行因子（其他建议、搜索结果）：编号、名字、说明、置信度、按钮
function FactorRow({
  factor,
  rank,
  confidence,
  reason,
  action,
}: {
  factor: Factor
  rank?: number
  confidence?: number
  reason?: string
  action: React.ReactNode
}) {
  return (
    <div
      role="listitem"
      style={{ display: 'flex', gap: 16, alignItems: 'center', padding: '13px 0', borderBottom: `1px solid ${C.lineSoft}` }}
    >
      {rank !== undefined && <Badge kind="grey">#{rank}</Badge>}
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ fontWeight: 500 }}>{factor.name}</div>
        <div style={{ color: C.muted, fontSize: 13 }}>
          {factor.code} · {factorLine(factor)}
        </div>
        {reason && (
          <div title={reason} style={{ color: C.muted, fontSize: 13, marginTop: 2, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
            {reason}
          </div>
        )}
      </div>
      {confidence !== undefined && <Mono muted>{percent(confidence)}</Mono>}
      <div style={{ flex: 'none' }}>{action}</div>
    </div>
  )
}

// 右边卡片：一条活动的全部审核内容
function Detail({
  m,
  activity,
  busy,
  onAction,
  onSaveConversion,
  onRemoveConversion,
}: {
  m: Mapping
  activity?: Activity
  busy: boolean
  onAction: (m: Mapping, action: ReviewAction, factor?: Factor) => Promise<void>
  onSaveConversion: (m: Mapping, factor: number, source: string) => Promise<boolean>
  onRemoveConversion: (m: Mapping) => Promise<boolean>
}) {
  const [searchOpen, setSearchOpen] = useState(false)
  const [results, setResults] = useState<Factor[] | null>(null)
  const [searching, setSearching] = useState(false)
  const [searchError, setSearchError] = useState<string | null>(null)
  const searchRef = useRef<HTMLDivElement>(null)

  const search = async (q: string) => {
    if (!q.trim()) return
    setSearching(true)
    setSearchError(null)
    try {
      setResults(await searchFactors(q.trim()))
    } catch (e) {
      setSearchError((e as Error).message)
    } finally {
      setSearching(false)
    }
  }

  const chooseAnother = () => {
    setSearchOpen(true)
    setTimeout(() => searchRef.current?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' }), 0)
  }

  // 备选因子右边的按钮：已经是现在的选择就标 Current
  const pick = (f: Factor) =>
    m.chosen?.id === f.id ? (
      <Status tone={m.status === 'approved' ? 'done' : 'idle'}>Current</Status>
    ) : (
      <Button size="small" disabled={busy} onClick={() => onAction(m, 'choose', f)}>
        Use this
      </Button>
    )

  const reason = m.suggestions.find((s) => s.factor.id === m.chosen?.id)?.reason
  const others = m.suggestions.filter((s) => s.factor.id !== m.chosen?.id)
  const name = activity?.name ?? `Activity ${m.activity_id}`
  const st = status(m)
  const lowConfidence = m.confidence !== null && m.confidence < LOW_CONFIDENCE

  return (
    <section aria-label={`Review of ${name}`}>
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 16, alignItems: 'flex-start' }}>
        <div style={{ minWidth: 0 }}>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 10 }}>
            <FlowTypeBadge type={activity?.flow_type ?? null} />
            {activity?.stage && <Badge kind="grey">{activity.stage}</Badge>}
            {activity?.category && <Badge kind="grey">{categoryLabel(activity.category)}</Badge>}
          </div>
          <h2 style={{ fontFamily: FONT_DISPLAY, fontSize: 24, fontWeight: 600, letterSpacing: -0.3, margin: 0, lineHeight: 1.25 }}>
            {name}
          </h2>
          <div style={{ marginTop: 4 }}>
            <Mono style={{ color: C.soft }}>{`${formatAmount(activity?.std_quantity ?? activity?.quantity ?? null)} ${unitOf(activity) ?? ''}`}</Mono>
          </div>
        </div>
        <Status tone={st.tone === 'idle' && m.status === 'suggested' ? 'attention' : st.tone}>
          {m.status === 'suggested' ? 'To review' : st.text}
        </Status>
      </div>

      {m.attention.length > 0 && (
        <CalmNote style={{ marginTop: 18 }}>
          {m.attention.map((r) => (
            <div key={r}>{ATTENTION_TEXT[r]}</div>
          ))}
        </CalmNote>
      )}

      <SectionLabel style={{ marginTop: 22 }}>Suggested factor</SectionLabel>
      {m.chosen ? (
        <div style={{ borderRadius: 14, boxShadow: `inset 0 0 0 1px ${C.line}`, padding: '18px 20px' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 16 }}>
            <div style={{ minWidth: 0 }}>
              <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
                <Badge kind="ef">EF</Badge>
                <span style={{ fontWeight: 600, fontSize: 16 }}>{m.chosen.name}</span>
                {m.changed_from_agent && (
                  <Tooltip title="Different from the agent's first choice">
                    <span style={{ fontSize: 12, color: C.muted, borderBottom: `1px dotted ${C.muted}` }}>Changed</span>
                  </Tooltip>
                )}
              </div>
              <div style={{ color: C.muted, fontSize: 13.5, marginTop: 6 }}>
                {m.chosen.code} · {factorLine(m.chosen)}
              </div>
            </div>
            {m.confidence !== null && (
              <div style={{ textAlign: 'right', flex: 'none' }}>
                <Mono style={{ fontSize: 20, fontWeight: 600, color: C.ink }}>{percent(m.confidence)}</Mono>
                <div style={{ color: lowConfidence ? C.amber : C.muted, fontSize: 12 }}>confidence</div>
              </div>
            )}
          </div>
          {reason && <p style={{ margin: '14px 0 0', color: C.soft, lineHeight: 1.6 }}>{reason}</p>}
          <UnitRow m={m} onSave={onSaveConversion} onRemove={onRemoveConversion} />
        </div>
      ) : m.no_suggestion ? (
        <Status tone="error">No suggestion</Status>
      ) : (
        <p style={{ color: C.soft, margin: 0 }}>The agent found no suitable factor among the candidates.</p>
      )}

      <div style={{ display: 'flex', gap: 10, marginTop: 18, flexWrap: 'wrap' }}>
        {m.status === 'suggested' ? (
          <>
            <Tooltip title={canAccept(m) ? undefined : 'Nothing to accept: choose a factor first'}>
              <Button
                type="primary"
                disabled={!canAccept(m)}
                loading={busy}
                icon={<Icon name="check" size={17} stroke={2.2} />}
                onClick={() => onAction(m, 'accept')}
              >
                {m.chosen || !canAccept(m) ? 'Accept' : 'Confirm no suitable factor'}
              </Button>
            </Tooltip>
            <Button onClick={chooseAnother}>Choose another</Button>
            {m.chosen && (
              <Button type="text" disabled={busy} onClick={() => onAction(m, 'no_suitable')} style={{ color: C.soft }}>
                No suitable factor
              </Button>
            )}
          </>
        ) : (
          <>
            <Button loading={busy} onClick={() => onAction(m, 'reopen')}>
              Undo
            </Button>
            <Button onClick={chooseAnother}>Choose another</Button>
            {m.status === 'approved' && (
              <Button type="text" disabled={busy} onClick={() => onAction(m, 'no_suitable')} style={{ color: C.soft }}>
                No suitable factor
              </Button>
            )}
          </>
        )}
      </div>

      {others.length > 0 && (
        <>
          <SectionLabel style={{ marginTop: 26, marginBottom: 2 }}>Other suggestions</SectionLabel>
          <div role="list" aria-label="Other suggestions">
            {others.map((s) => (
              <FactorRow key={s.rank} factor={s.factor} rank={s.rank} confidence={s.confidence} reason={s.reason} action={pick(s.factor)} />
            ))}
          </div>
        </>
      )}

      {searchOpen && (
        <div ref={searchRef}>
          <SectionLabel style={{ marginTop: 26 }}>Search the factor library</SectionLabel>
          <Input.Search
            autoFocus
            placeholder="Words in the factor name, or a code such as S0299"
            enterButton="Search"
            loading={searching}
            onSearch={search}
            aria-label="Search the factor library"
          />
          {searchError && <Alert style={{ marginTop: 8 }} type="error" title={searchError} showIcon />}
          {results !== null &&
            (results.length === 0 ? (
              <Typography.Paragraph type="secondary" style={{ marginTop: 8 }}>
                No factor contains all of these words.
              </Typography.Paragraph>
            ) : (
              <div role="list" aria-label="Search results" style={{ marginTop: 4 }}>
                {results.map((f) => (
                  <FactorRow key={f.id} factor={f} action={pick(f)} />
                ))}
              </div>
            ))}
        </div>
      )}
    </section>
  )
}

type Filter = 'attention' | 'open' | 'all'

interface Props {
  datapoint: Datapoint | null
  focusActivityId?: number | null // 从结果页跳过来：选中这条活动
  onChanged?: () => void // 审核后通知 App（侧栏的待审数字）
  go?: Go
}

export default function ReviewPage({ datapoint, focusActivityId = null, onChanged, go }: Props) {
  const [activities, setActivities] = useState<Map<number, Activity>>(new Map())
  const [mappings, setMappings] = useState<Mapping[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [filter, setFilter] = useState<Filter>('all')
  const [selectedId, setSelectedId] = useState<number | null>(null) // 右栏显示的那条（映射 id）
  const [busy, setBusy] = useState<number | null>(null) // 正在保存的行
  const [confirming, setConfirming] = useState(false)
  const [toast, toastHolder] = message.useMessage()
  const listRef = useRef<HTMLDivElement>(null)
  const id = datapoint?.id

  // 读活动和映射（需要注意的排在前面）；批量确认后也用它重新读
  const fetchAll = useCallback(async (datapointId: number) => {
    const [acts, rows] = await Promise.all([listActivities(datapointId), listMappings(datapointId, 'attention')])
    return { activities: new Map(acts.map((a) => [a.id, a])), rows }
  }, [])

  useEffect(() => {
    if (id === undefined) return
    let active = true // 换 datapoint 后，旧的请求回来了也不用
    fetchAll(id)
      .then((r) => {
        if (!active) return
        setActivities(r.activities)
        setMappings(r.rows)
        // 从结果页跳过来就选那一条，否则选第一条
        const focus = r.rows.find((m) => m.activity_id === focusActivityId)
        setSelectedId(focus?.id ?? r.rows[0]?.id ?? null)
      })
      .catch((e) => active && setError((e as Error).message))
    return () => {
      active = false
    }
  }, [id, fetchAll, focusActivityId])

  // 选中的那条在左栏里滚到看得见的地方（从结果页跳过来、自动跳到下一条时）
  useEffect(() => {
    if (selectedId === null) return
    listRef.current
      ?.querySelector(`[data-mapping="${selectedId}"]`)
      ?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
  }, [selectedId])

  const counts = useMemo(() => {
    const rows = mappings ?? []
    return {
      attention: rows.filter((m) => m.attention.length > 0).length,
      open: rows.filter((m) => m.status === 'suggested').length,
      all: rows.length,
      routine: rows.filter(isRoutine).length,
    }
  }, [mappings])

  if (!datapoint) {
    return (
      <>
        <PageHeader title="Review" />
        <Empty style={{ marginTop: 48 }} description="Choose a study in the side bar to review its factors." />
      </>
    )
  }
  if (error) return <Alert style={{ marginTop: 24 }} type="error" title={error} showIcon />
  if (mappings === null) return <Typography.Paragraph style={{ marginTop: 24 }}>Loading…</Typography.Paragraph>
  if (mappings.length === 0) {
    return (
      <>
        <PageHeader title="Review" subtitle="Check the factor the agent suggested for each activity." />
        <Card>
          <Empty
            style={{ margin: '24px 0' }}
            description="No suggested factors yet. Import the activity data and run “Match emission factors” in Inventory first."
          >
            <Button type="primary" onClick={() => go?.('inventory')}>
              Open Inventory
            </Button>
          </Empty>
        </Card>
      </>
    )
  }

  const nameOf = (m: Mapping) => activities.get(m.activity_id)?.name ?? `Activity ${m.activity_id}`
  const shown = mappings.filter((m) =>
    filter === 'attention' ? m.attention.length > 0 : filter === 'open' ? m.status === 'suggested' : true,
  )
  // 选中的那条被筛选掉了（换了筛选、或做完后不再属于“待审”）→ 显示清单里第一条
  const selected = shown.find((m) => m.id === selectedId) ?? shown[0] ?? null

  // 做完一条：跳到它后面第一条待审的（到底了从头找）；没有了就留在原处
  const nextOpen = (after: number, rows: Mapping[]) => {
    const list = rows.filter((m) =>
      filter === 'attention' ? m.attention.length > 0 : filter === 'open' ? m.status === 'suggested' || m.id === after : true,
    )
    const i = list.findIndex((m) => m.id === after)
    const ordered = [...list.slice(i + 1), ...list.slice(0, Math.max(i, 0))]
    return ordered.find((m) => m.status === 'suggested')?.id ?? after
  }

  // 一条改完：用后端返回的新行替换旧行（位置不变）；决定做完且没有遗留问题时跳到下一条
  const act = async (m: Mapping, action: ReviewAction, factor?: Factor) => {
    setBusy(m.id)
    try {
      const updated = await reviewMapping(m.id, action, factor?.id)
      const rows = mappings.map((r) => (r.id === m.id ? updated : r))
      setMappings(rows)
      onChanged?.()
      const what =
        action === 'reopen'
          ? 'back to review'
          : action === 'no_suitable' || !updated.chosen
            ? 'no suitable factor'
            : updated.chosen.name
      toast.success(`Saved: ${nameOf(m)} → ${what}`)
      if (updated.status !== 'suggested' && updated.attention.length === 0) setSelectedId(nextOpen(m.id, rows))
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setBusy(null)
    }
  }

  // 换算保存 / 删除：成功返回 true（编辑框收起）
  const saveConversion = async (m: Mapping, factor: number, source: string) => {
    try {
      const updated = await setConversion(m.id, factor, source)
      setMappings((rows) => rows?.map((r) => (r.id === m.id ? updated : r)) ?? null)
      onChanged?.()
      toast.success(`Saved: 1 ${updated.conversion?.from_unit} = ${factor} ${updated.conversion?.to_unit} for ${nameOf(m)}`)
      return true
    } catch (e) {
      toast.error((e as Error).message)
      return false
    }
  }

  const dropConversion = async (m: Mapping) => {
    try {
      const updated = await removeConversion(m.id)
      setMappings((rows) => rows?.map((r) => (r.id === m.id ? updated : r)) ?? null)
      onChanged?.()
      toast.success(`Removed the conversion for ${nameOf(m)}`)
      return true
    } catch (e) {
      toast.error((e as Error).message)
      return false
    }
  }

  // 一键接受常规的建议（置信度 ≥ 90%、没有其他问题）：用批量确认接口
  const acceptRoutine = async () => {
    setConfirming(true)
    try {
      const r = await confirmMappings(datapoint.id, mappings.filter(isRoutine).map((m) => m.id))
      const fresh = await fetchAll(datapoint.id)
      setActivities(fresh.activities)
      setMappings(fresh.rows)
      onChanged?.()
      toast.success(
        `Accepted ${r.confirmed} ${r.confirmed === 1 ? 'suggestion' : 'suggestions'}` +
          (r.skipped.length ? `; ${r.skipped.length} skipped (already reviewed or nothing to accept)` : ''),
      )
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setConfirming(false)
    }
  }

  const reviewed = counts.all - counts.open
  return (
    <div>
      {toastHolder}
      <PageHeader
        title="Review"
        subtitle="Check the factor the agent suggested for each activity."
        actions={
          <>
            <span style={{ color: C.muted, whiteSpace: 'nowrap' }}>
              {reviewed} of {counts.all} reviewed
            </span>
            <Popconfirm
              title={`Accept ${counts.routine} suggestions?`}
              description={`Every suggestion with confidence ≥ ${LOW_CONFIDENCE * 100}% and no other issue. You can undo any of them.`}
              okText="Accept all"
              onConfirm={acceptRoutine}
              disabled={counts.routine === 0}
            >
              <Tooltip title={counts.routine === 0 ? `No open suggestion with confidence ≥ ${LOW_CONFIDENCE * 100}% and no other issue` : undefined}>
                <Button disabled={counts.routine === 0} loading={confirming} icon={<Icon name="sparkle" size={17} />}>
                  Accept {counts.routine} high-confidence
                </Button>
              </Tooltip>
            </Popconfirm>
            <ContinueButton label="Continue to Results" onClick={() => go?.('results')} />
          </>
        }
      />

      <div style={{ display: 'grid', gridTemplateColumns: '380px minmax(0, 1fr)', gap: 18, alignItems: 'start' }}>
        {/* 左边：清单（单独滚动） */}
        <Card padding="0 0 10px" style={{ position: 'sticky', top: 16 }}>
          <div style={{ padding: '18px 16px 12px' }}>
            <Segmented<Filter>
              block
              style={{ fontSize: 14 }}
              value={filter}
              onChange={setFilter}
              options={[
                { value: 'all', label: `All ${counts.all}` },
                { value: 'open', label: `To review ${counts.open}` },
                { value: 'attention', label: `Attention ${counts.attention}` },
              ]}
            />
          </div>
          <div
            ref={listRef}
            role="listbox"
            aria-label="Activities to review"
            style={{ maxHeight: 'calc(100vh - 260px)', overflowY: 'auto', padding: '0 8px' }}
          >
            {shown.length === 0 && (
              <Typography.Paragraph type="secondary" style={{ padding: 16 }}>
                Nothing here.
              </Typography.Paragraph>
            )}
            {shown.map((m) => {
              const active = m.id === selected?.id
              const st = status(m)
              return (
                <div
                  key={m.id}
                  role="option"
                  aria-selected={active}
                  data-mapping={m.id}
                  tabIndex={0}
                  className={active ? undefined : 'cradle-row'}
                  onClick={() => setSelectedId(m.id)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') setSelectedId(m.id)
                  }}
                  style={{
                    display: 'flex',
                    gap: 12,
                    alignItems: 'center',
                    padding: '12px 14px',
                    borderRadius: 12,
                    marginBottom: 2,
                    cursor: 'pointer',
                    background: active ? C.leafTint : undefined,
                  }}
                >
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div
                      style={{
                        fontWeight: active ? 600 : 500,
                        whiteSpace: 'nowrap',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                      }}
                    >
                      {nameOf(m)}
                    </div>
                    <div style={{ marginTop: 4 }}>
                      <Status tone={st.tone} size={13} weight={500}>
                        {st.text}
                      </Status>
                    </div>
                  </div>
                  <Mono muted style={{ fontSize: 12.5 }}>
                    {m.confidence !== null ? percent(m.confidence) : '–'}
                  </Mono>
                </div>
              )
            })}
          </div>
        </Card>
        {/* 右边：选中那条 */}
        <Card padding="22px 26px 24px">
          {selected && (
            <Detail
              key={selected.id} // 换一条时搜索框和结果清空
              m={selected}
              activity={activities.get(selected.activity_id)}
              busy={busy === selected.id}
              onAction={act}
              onSaveConversion={saveConversion}
              onRemoveConversion={dropConversion}
            />
          )}
        </Card>
      </div>
    </div>
  )
}
