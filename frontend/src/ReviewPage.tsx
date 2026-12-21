import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Alert, AutoComplete, Button, Empty, Input, InputNumber, Modal, Popover, Segmented, Space, Table, Tooltip, Typography, message } from 'antd'
import type { TableColumnsType } from 'antd'
import {
  confirmMappings,
  enterFactor,
  getAiEvaluation,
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
  type ManualFactorInput,
  type Mapping,
  type RunScope,
  type ReviewAction,
} from './api'
import { CHECK_CONFIDENCE, factorLine, formatAmount, formatCell, isRoutine, LOW_CONFIDENCE, tierAccuracy, tierOf, type Tier } from './format'
import Icon from './Icon'
import { RunMenu } from './AgentRunPanel'
import { runConfirmText, useAgentRun } from './agentRun'
import ManualFactorDrawer from './ManualFactorDrawer'
import type { Go } from './pages'
import Status, { type Tone } from './Status'
import { C, CARD, FONT_DISPLAY, NUM } from './theme'
import { Badge, CalmNote, Card, ContinueButton, Mono, NoStudy, PageHeader, SectionLabel } from './ui'
import { useCanEdit } from './user'

// ③ 审核页（#9）。10/30 按用户的审核流程改成一张表，不用逐条点开：
// - 每行直接看到活动和 Agent 的第 1 个建议（因子、来源、单位、置信度、状态）
// - 勾选多行 → 一次接受第 1 个建议，或一次标“没有合适因子”（FR-11 批量确认）；“Select all ≥ 90%” 一键勾选高置信度的
// - 第 1 个不对 → 展开这一行：#1–#3 三张卡片并排，点 “Use this” 直接换；都不对就在下面搜因子库换一个，
//   因子库里也没有就 “Enter a factor” 手动录入（FR-10，右侧抽屉），或标没有合适因子
// - 单位不同又没填换算的行，批量接受时跳过（没有换算算不出结果），展开后填换算
// 每个操作后端都写审计日志（Overview 的 Recent activity → View all 可以看全部）。
// 12/21 审核分流：待审的行按置信度分三档（format.ts 的 tierOf，依据见那里）。表格上方一张汇总卡，每档写条数、
// 建议怎么做和评估里的实际准确率（GET /ai-evaluation，没测过就不写），筛选按钮也按三档分。
// “比较选项”那一档：筛到它时行直接展开三个建议（只在主动筛这一档时，免得 All 里整张表被卡片撑长）。

const ATTENTION_TEXT: Record<Attention, string> = {
  no_suggestion: 'The request failed: choose a factor below or run the matching again.',
  no_suitable_factor: 'The agent found no suitable factor: confirm it, search the library or enter a factor.',
  low_confidence: `Confidence is below ${LOW_CONFIDENCE * 100}%: check the factor before accepting.`,
  unit_mismatch: 'The factor uses a different unit: add a conversion.',
}

// 12/21：置信度低的提示按档位说该怎么做（依据同 format.ts 的 tierOf）
function lowConfidenceText(m: Mapping): string {
  return tierOf(m) === 'compare'
    ? `Confidence ${CHECK_CONFIDENCE * 100}–${LOW_CONFIDENCE * 100}%: when the first choice is wrong, the right factor is often the second or third suggestion. Compare them before accepting.`
    : `Confidence below ${CHECK_CONFIDENCE * 100}%: the right factor may not be among the suggestions. If none fits, search the library below.`
}

// 左栏每条下面的一行短状态
const ATTENTION_SHORT: Record<Attention, string> = {
  no_suggestion: 'Request failed',
  no_suitable_factor: 'No suitable factor',
  low_confidence: 'Low confidence',
  unit_mismatch: 'Unit differs',
}

const unitOf = (a?: Activity) => a?.std_unit ?? a?.unit ?? null
const percent = (x: number) => `${Math.round(x * 100)}%`

// 12/21 用户：“Careful review · No suitable factor” 折行不好看 → 第一行只写状态 / 档位，其他要注意的放第二行小字
function status(m: Mapping): { tone: Tone; text: string; note?: string; hollow?: boolean } {
  if (m.status === 'approved') {
    return m.attention.includes('unit_mismatch')
      ? { tone: 'attention', text: 'Accepted', note: 'Unit differs' }
      : { tone: 'done', text: 'Accepted' }
  }
  if (m.status === 'rejected') return { tone: 'idle', text: 'No factor (confirmed)' }
  // 待审：先写档位，再写其他要注意的（置信度低已经由档位说明，不重复）
  const tier = tierOf(m) as Tier
  const extra = m.attention.filter((r) => r !== 'low_confidence').map((r) => ATTENTION_SHORT[r])
  return {
    tone: tier === 'careful' || extra.length > 0 ? 'attention' : 'idle',
    text: TIERS[tier].label,
    note: extra.length > 0 ? extra.join(' · ') : undefined,
    hollow: tier === 'compare',
  }
}

// 三档的名字和说明（汇总卡、筛选按钮、状态列共用）
// 12/21 用户：字要少 → 每档一句短说明（完整的意思在 Guide 和展开行的提示里）
const TIERS: Record<Tier, { label: string; what: string }> = {
  quick: { label: 'Quick confirm', what: `${LOW_CONFIDENCE} and above · a glance is enough` },
  compare: { label: 'Compare the options', what: `${CHECK_CONFIDENCE}–${LOW_CONFIDENCE} · often the 2nd or 3rd suggestion` },
  careful: { label: 'Careful review', what: `Below ${CHECK_CONFIDENCE} · may need a library search` },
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
    // 单位相同：不用换算，直接说明（10/28 修：以前显示 “1 kWh → 1 kWh”）
    body = <span style={{ color: C.muted, fontSize: 13.5 }}>Same unit ({m.unit}), no conversion needed</span>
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

// 搜索结果的一行：名字、编号和说明、按钮
// 因子库搜索（下拉选择）：输入关键词（停顿 0.3 秒或按 Enter）→ 结果出现在输入框下面的浮动列表里；
// 点一条 = 换上并接受（现在选的那条 = 接受），选完下拉自动关闭、输入框清空，页面上不留结果。
// 点 × 或删光关键词也会关闭。参考常见的“从很多选项里挑一个”的做法（如 Linear、GitHub 的选择器）
function FactorPicker({ m, busy, onPick }: { m: Mapping; busy: boolean; onPick: (f: Factor) => void }) {
  const [q, setQ] = useState('')
  const [results, setResults] = useState<Factor[] | null>(null)
  const [searching, setSearching] = useState(false)
  const [searchError, setSearchError] = useState<string | null>(null)
  const latest = useRef('') // 只用最后一次搜索的结果（先发的请求晚回来时丢掉）
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)

  const clear = () => {
    if (timer.current) clearTimeout(timer.current)
    latest.current = ''
    setResults(null)
    setSearchError(null)
    setSearching(false)
  }

  const search = async (text: string) => {
    if (timer.current) clearTimeout(timer.current)
    const term = text.trim()
    if (!term) return clear()
    latest.current = term
    setSearching(true)
    setSearchError(null)
    try {
      const found = await searchFactors(term)
      if (latest.current === term) setResults(found)
    } catch (e) {
      if (latest.current === term) setSearchError((e as Error).message)
    } finally {
      if (latest.current === term) setSearching(false)
    }
  }

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current)
    },
    [],
  )

  const options = (results ?? []).map((f) => {
    const current = m.chosen?.id === f.id
    return {
      value: String(f.id),
      // 已审核且就是现在这个因子：不用再选
      disabled: current && m.status !== 'suggested',
      label: (
        <div style={{ display: 'flex', gap: 12, alignItems: 'center', padding: '3px 0' }}>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ fontWeight: 500, color: C.ink, whiteSpace: 'normal' }}>{f.name}</div>
            <div style={{ color: C.muted, fontSize: 12.5 }}>
              {f.code} · {factorLine(f)}
            </div>
          </div>
          {current && <span style={{ color: C.muted, fontSize: 12.5, flex: 'none' }}>Current</span>}
        </div>
      ),
    }
  })

  return (
    <div style={{ flex: '1 1 320px', maxWidth: 520 }}>
      <AutoComplete
        value={q}
        options={options}
        open={q.trim() !== '' && results !== null}
        onChange={(v: string) => {
          setQ(v)
          if (timer.current) clearTimeout(timer.current)
          if (!v.trim()) clear()
          else timer.current = setTimeout(() => void search(v), 300)
        }}
        onSelect={(id: string) => {
          const f = results?.find((x) => String(x.id) === id)
          setQ('')
          clear()
          if (f) onPick(f)
        }}
        notFoundContent={<span style={{ color: C.muted }}>No factor contains all of these words.</span>}
        popupMatchSelectWidth={520}
        virtual={false}
        disabled={busy}
        style={{ width: '100%' }}
      >
        <Input.Search
          placeholder="Search the factor library"
          enterButton="Search"
          allowClear
          loading={searching}
          onSearch={(v) => void search(v)}
          aria-label="Search the factor library"
        />
      </AutoComplete>
      {searchError && <Alert style={{ marginTop: 8 }} type="error" title={searchError} showIcon />}
    </div>
  )
}

// 展开的一行：Agent 的 #1–#3 并排（理由、置信度），点 Use this 直接换；下面搜因子库、标没有合适因子、撤销
function RowOptions({
  m,
  busy,
  onAction,
  onSaveConversion,
  onRemoveConversion,
  onEnterFactor,
}: {
  m: Mapping
  busy: boolean
  onAction: (m: Mapping, action: ReviewAction, factor?: Factor) => Promise<void>
  onEnterFactor: (m: Mapping) => void
  onSaveConversion: (m: Mapping, factor: number, source: string) => Promise<boolean>
  onRemoveConversion: (m: Mapping) => Promise<boolean>
}) {
  // 卡片 / 搜索结果右边的按钮：现在选的这个 → 待审时 “Accept”、已接受时标 Current；其他 → Use this（直接换上并接受）
  const pick = (f: Factor, primary = false) =>
    m.chosen?.id === f.id ? (
      m.status === 'suggested' ? (
        <Button size="small" type="primary" loading={busy} onClick={() => onAction(m, 'accept')}>
          Accept
        </Button>
      ) : (
        <Status tone="done">Current</Status>
      )
    ) : (
      <Button size="small" type={primary ? 'primary' : 'default'} disabled={busy} onClick={() => onAction(m, 'choose', f)}>
        Use this
      </Button>
    )

  const suggestions = [...m.suggestions].sort((a, b) => a.rank - b.rank)
  return (
    <div style={{ padding: '6px 4px 6px 4px' }}>
      {m.attention.length > 0 && (
        <CalmNote style={{ marginBottom: 14 }}>
          {m.attention.map((r) => (
            <div key={r}>{r === 'low_confidence' ? lowConfidenceText(m) : ATTENTION_TEXT[r]}</div>
          ))}
        </CalmNote>
      )}
      <SectionLabel>{suggestions.length > 0 ? "The agent's suggestions" : 'The agent gave no candidates for this activity'}</SectionLabel>
      {suggestions.length > 0 && (
        <div role="list" aria-label="Agent suggestions" style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 12 }}>
          {suggestions.map((s) => {
            const current = m.chosen?.id === s.factor.id
            return (
              <div
                key={s.rank}
                role="listitem"
                aria-label={`#${s.rank} ${s.factor.name}`}
                style={{
                  background: C.surface,
                  borderRadius: 12,
                  padding: '12px 14px',
                  boxShadow: `inset 0 0 0 ${current ? 1.5 : 1}px ${current ? C.leafSoft : C.line}`,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 6,
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12.5, color: C.muted }}>
                  <span>
                    #{s.rank}
                    {current ? ' · current' : ''}
                  </span>
                  <Mono muted style={{ fontSize: 12.5 }}>
                    {percent(s.confidence)}
                  </Mono>
                </div>
                <div style={{ fontWeight: 500, lineHeight: 1.35 }}>{s.factor.name}</div>
                <div style={{ color: C.muted, fontSize: 12.5 }}>
                  {s.factor.code} · {factorLine(s.factor)}
                </div>
                <Typography.Paragraph
                  ellipsis={{ rows: 3, tooltip: s.reason }}
                  style={{ margin: 0, color: C.soft, fontSize: 13, lineHeight: 1.5 }}
                >
                  {s.reason}
                </Typography.Paragraph>
                <div style={{ marginTop: 'auto', paddingTop: 4 }}>{pick(s.factor)}</div>
              </div>
            )
          })}
        </div>
      )}

      <UnitRow m={m} onSave={onSaveConversion} onRemove={onRemoveConversion} />

      {/* 11/18 用户选的布局 B：左边搜因子库；右边几个纯文字按钮（录入因子 | 没有合适因子 | 撤销），细竖线隔开 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginTop: 16 }}>
        <span style={{ fontWeight: 600, color: C.soft, fontSize: 13.5 }}>None fits?</span>
        <FactorPicker
          m={m}
          busy={busy}
          onPick={(f) => (m.chosen?.id === f.id ? onAction(m, 'accept') : onAction(m, 'choose', f))}
        />
        <div style={{ flex: 1 }} />
        <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          {[
            <Button key="enter" type="text" disabled={busy} onClick={() => onEnterFactor(m)} style={{ color: C.leaf, fontWeight: 500 }}>
              Enter a factor
            </Button>,
            m.status !== 'rejected' && (
              <Button key="none" type="text" disabled={busy} onClick={() => onAction(m, 'no_suitable')} style={{ color: C.soft }}>
                Mark no suitable factor
              </Button>
            ),
            m.status !== 'suggested' && (
              <Button key="undo" type="text" disabled={busy} onClick={() => onAction(m, 'reopen')} style={{ color: C.soft }}>
                Undo review
              </Button>
            ),
          ]
            .filter(Boolean)
            .flatMap((b, i) => (i === 0 ? [b] : [<span key={`sep${i}`} aria-hidden style={{ width: 1, height: 16, background: C.line }} />, b]))}
        </div>
      </div>
    </div>
  )
}

type Filter = 'all' | Tier | 'done'

interface Props {
  datapoint: Datapoint | null
  focusActivityId?: number | null // 从结果页跳过来：展开这条活动
  onChanged?: () => void // 审核后通知 App（侧栏的待审数字）
  go?: Go
  reloadKey?: number // 12/19 在 Ask 里确认 / 撤销了提议：变了就重新读表格
}

// 批量接受只接受“有因子、单位不用换算（或已填换算）”的待审行
const bulkAcceptable = (m: Mapping) => m.status === 'suggested' && m.chosen !== null && !m.attention.includes('unit_mismatch')

export default function ReviewPage({ datapoint, focusActivityId = null, onChanged, go, reloadKey = 0 }: Props) {
  const [activities, setActivities] = useState<Map<number, Activity>>(new Map())
  const [mappings, setMappings] = useState<Mapping[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [filter, setFilter] = useState<Filter>('all')
  const [selected, setSelected] = useState<number[]>([]) // 勾选的行（映射 id）
  const [expanded, setExpanded] = useState<number[]>([]) // 展开的行
  const [busy, setBusy] = useState<number | null>(null) // 正在保存的行
  const [bulkBusy, setBulkBusy] = useState(false)
  const [entering, setEntering] = useState<Mapping | null>(null) // 正在手动录入因子的行（FR-10）
  const [accuracy, setAccuracy] = useState<Record<Tier, number | null>>(tierAccuracy(null))
  useEffect(() => {
    // 评估结果读不到（没跑过、接口出错）只是不写准确率，页面照常
    getAiEvaluation()
      .then((e) => setAccuracy(tierAccuracy(e.calibration)))
      .catch(() => {})
  }, [])
  const [toast, toastHolder] = message.useMessage()
  const id = datapoint?.id

  // 读活动和映射（需要注意的排在前面）；批量操作后也用它重新读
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
        // 从结果页跳过来：展开那一条
        const focus = r.rows.find((m) => m.activity_id === focusActivityId)
        if (focus) setExpanded([focus.id])
      })
      .catch((e) => active && setError((e as Error).message))
    return () => {
      active = false
    }
  }, [id, fetchAll, focusActivityId, reloadKey]) // reloadKey：12/19 在 Ask 里确认了提议后重新读

  // 展开的那条（从结果页跳过来时）滚到看得见的地方
  useEffect(() => {
    if (focusActivityId === null || expanded.length === 0) return
    document
      .querySelector(`[data-row-key="${expanded[0]}"]`)
      ?.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 只在第一次展开时滚动
  }, [mappings === null])

  // 12/15 用户：匹配因子属于第 ③ 步 → 从 Inventory 挪到这页（12/16 起放在 Suggested factor 列标题旁，见下）
  const n = activities.size
  const unmatched = useMemo(() => {
    const suggested = new Set((mappings ?? []).filter((m) => !m.no_suggestion).map((m) => m.activity_id))
    return [...activities.keys()].filter((a) => !suggested.has(a)).length
  }, [activities, mappings])
  // 12/16 用户：Match factors 按钮和 Inventory 的 Classify 一样——放在 “Suggested factor” 列标题上，平时只是小图标，
  // 还有没匹配的活动时写出 “Match” 并在表格上方提示；选了菜单项先确认再运行。运行状态只留一份（列标题会渲染两次）
  const matchRun = useAgentRun('match', id ?? null, () => {
    if (id === undefined) return
    fetchAll(id)
      .then((r) => {
        setActivities(r.activities)
        setMappings(r.rows)
      })
      .catch((e) => setError((e as Error).message))
    onChanged?.()
  })
  const [modal, modalHolder] = Modal.useModal()
  const canEdit = useCanEdit()
  const askMatch = (scope: RunScope) => {
    const t = runConfirmText('match', scope, matchRun.run !== null, n, unmatched)
    void modal.confirm({ ...t, cancelText: 'Cancel', onOk: () => matchRun.start(scope) })
  }
  const matchMenu = (
    <RunMenu kind="match" state={matchRun} missing={unmatched} disabled={n === 0} status={`${n - unmatched}/${n}`} onPick={askMatch} />
  )

  const counts = useMemo(() => {
    const rows = mappings ?? []
    return {
      all: rows.length,
      open: rows.filter((m) => m.status === 'suggested').length,
      quick: rows.filter((m) => tierOf(m) === 'quick').length,
      compare: rows.filter((m) => tierOf(m) === 'compare').length,
      careful: rows.filter((m) => tierOf(m) === 'careful').length,
      done: rows.filter((m) => m.status !== 'suggested').length,
      routine: rows.filter(isRoutine),
    }
  }, [mappings])

  if (!datapoint) {
    return (
      <>
        <PageHeader title="Match & review" subtitle="Let the agent suggest emission factors, then accept or change them." />
        <NoStudy />
      </>
    )
  }
  if (error) return <Alert style={{ marginTop: 24 }} type="error" title={error} showIcon />
  if (mappings === null) return <Typography.Paragraph style={{ marginTop: 24 }}>Loading…</Typography.Paragraph>
  if (mappings.length === 0) {
    return (
      <>
        <PageHeader title="Match & review" subtitle="Let the agent suggest emission factors, then accept or change them." />
        {modalHolder}
        <Card>
          {n === 0 ? (
            <Empty style={{ margin: '24px 0' }} description="No activities yet. Import the activity data in Inventory first.">
              <Button type="primary" onClick={() => go?.('inventory')}>
                Open Inventory
              </Button>
            </Empty>
          ) : (
            <Empty
              style={{ margin: '24px 0' }}
              description="No suggested factors yet. The agent suggests up to three emission factors per activity, with its reasons."
            >
              {canEdit && (
                <Button
                  type="primary"
                  icon={<Icon name="target" size={16} />}
                  loading={matchRun.running}
                  onClick={() => askMatch('all')}
                >
                  {matchRun.running && matchRun.run && matchRun.run.total > 0
                    ? `Matching… ${matchRun.run.processed} / ${matchRun.run.total}`
                    : 'Match emission factors'}
                </Button>
              )}
            </Empty>
          )}
        </Card>
      </>
    )
  }

  const nameOf = (m: Mapping) => activities.get(m.activity_id)?.name ?? `Activity ${m.activity_id}`
  // 一档里置信度低的排前面（最可能错的先看）；All 和 Reviewed 保持后端的顺序（要注意的在前）
  const shown =
    filter === 'all'
      ? mappings
      : filter === 'done'
        ? mappings.filter((m) => m.status !== 'suggested')
        : mappings.filter((m) => tierOf(m) === filter).sort((a, b) => (a.confidence ?? -1) - (b.confidence ?? -1))
  const pickFilter = (f: Filter) => {
    setFilter(f)
    setSelected([])
    // “比较选项”：直接展开三个建议；离开这一档就收起
    setExpanded(f === 'compare' ? mappings.filter((m) => tierOf(m) === 'compare').map((m) => m.id) : [])
  }
  const replace = (updated: Mapping) => setMappings((rows) => rows?.map((r) => (r.id === updated.id ? updated : r)) ?? null)
  const toggle = (mid: number) => setExpanded((ex) => (ex.includes(mid) ? ex.filter((x) => x !== mid) : [...ex, mid]))

  // 一条改完：用后端返回的新行替换旧行（位置不变）；决定做完且没有遗留问题时收起这一行
  const act = async (m: Mapping, action: ReviewAction, factor?: Factor) => {
    setBusy(m.id)
    try {
      const updated = await reviewMapping(m.id, action, factor?.id)
      replace(updated)
      setSelected((sel) => sel.filter((x) => x !== m.id))
      onChanged?.()
      const what =
        action === 'reopen'
          ? 'back to review'
          : action === 'no_suitable' || !updated.chosen
            ? 'no suitable factor'
            : updated.chosen.name
      toast.success(`Saved: ${nameOf(m)} → ${what}`)
      if (updated.status !== 'suggested' && updated.attention.length === 0) setExpanded((ex) => ex.filter((x) => x !== m.id))
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setBusy(null)
    }
  }

  // 手动录入因子（FR-10）：存进因子库并选上；成功返回 true（抽屉关闭）
  const saveManual = async (m: Mapping, input: ManualFactorInput) => {
    setBusy(m.id)
    try {
      const updated = await enterFactor(m.id, input)
      replace(updated)
      setSelected((sel) => sel.filter((x) => x !== m.id))
      onChanged?.()
      toast.success(`Saved: ${nameOf(m)} → ${updated.chosen?.name} (${updated.chosen?.code})`)
      if (updated.attention.length === 0) setExpanded((ex) => ex.filter((x) => x !== m.id))
      return true
    } catch (e) {
      toast.error((e as Error).message)
      return false
    } finally {
      setBusy(null)
    }
  }

  // 换算保存 / 删除：成功返回 true（编辑框收起）
  const saveConversion = async (m: Mapping, factor: number, source: string) => {
    try {
      const updated = await setConversion(m.id, factor, source)
      replace(updated)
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
      replace(updated)
      onChanged?.()
      toast.success(`Removed the conversion for ${nameOf(m)}`)
      return true
    } catch (e) {
      toast.error((e as Error).message)
      return false
    }
  }

  const reload = async () => {
    const fresh = await fetchAll(datapoint.id)
    setActivities(fresh.activities)
    setMappings(fresh.rows)
    onChanged?.()
  }

  // 批量：接受勾选行的第 1 个建议（单位要换算、或没有因子的跳过，留着待审）
  const chosenRows = mappings.filter((m) => selected.includes(m.id))
  const needConversion = chosenRows.filter((m) => m.status === 'suggested' && m.attention.includes('unit_mismatch')).length
  // Agent 说没有合适因子的待审行：批量接受同样会跳过（要用 Mark no suitable factor 确认）
  const noFactor = chosenRows.filter((m) => m.status === 'suggested' && m.chosen === null).length
  const stayOpenText = (() => {
    const n = selected.length
    const conv = `${needConversion} ${needConversion === 1 ? 'needs' : 'need'} a unit conversion`
    const none = `${noFactor} ${noFactor === 1 ? 'has' : 'have'} no suggested factor`
    if (needConversion && noFactor) return `${needConversion + noFactor} of ${n} will stay open: ${conv}, ${none}`
    if (needConversion) return `${needConversion} of ${n} ${conv.slice(String(needConversion).length + 1)} and will stay open`
    if (noFactor) return `${noFactor} of ${n} ${none.slice(String(noFactor).length + 1)} and will stay open`
    return null
  })()
  const acceptSelected = async () => {
    const ok = chosenRows.filter(bulkAcceptable)
    const skipped = chosenRows.length - ok.length
    setBulkBusy(true)
    try {
      const r = ok.length ? await confirmMappings(datapoint.id, ok.map((m) => m.id)) : { confirmed: 0, skipped: [] }
      await reload()
      setSelected([])
      const left = skipped + r.skipped.length
      toast.success(
        `Accepted ${r.confirmed} ${r.confirmed === 1 ? 'suggestion' : 'suggestions'}` +
          (left ? `; ${left} skipped (needs a unit conversion or has no factor to accept)` : ''),
      )
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setBulkBusy(false)
    }
  }

  // 批量：勾选的行都标“没有合适因子”
  const noFactorSelected = async () => {
    setBulkBusy(true)
    try {
      for (const m of chosenRows) await reviewMapping(m.id, 'no_suitable')
      await reload()
      setSelected([])
      toast.success(`Marked ${chosenRows.length} as no suitable factor`)
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setBulkBusy(false)
    }
  }

  const columns: TableColumnsType<Mapping> = [
    {
      title: 'Activity',
      key: 'activity',
      width: '30%',
      render: (_, m) => {
        const a = activities.get(m.activity_id)
        return (
          <div>
            <div style={{ fontWeight: 500 }}>{nameOf(m)}</div>
            <div style={{ color: C.muted, fontSize: 13 }}>
              {a?.stage ?? 'No stage'} ·{' '}
              <Mono muted style={{ fontSize: 12.5 }}>{`${formatAmount(a?.std_quantity ?? a?.quantity ?? null)} ${unitOf(a) ?? ''}`}</Mono>
            </div>
          </div>
        )
      },
    },
    {
      title: (
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
          Suggested factor {matchMenu}
        </span>
      ),
      key: 'factor',
      render: (_, m) =>
        m.chosen ? (
          <div>
            <div>
              {m.chosen.name}
              {m.changed_from_agent && (
                <Tooltip title="Different from the agent's first choice">
                  <span style={{ marginLeft: 8, fontSize: 12, color: C.muted, borderBottom: `1px dotted ${C.muted}` }}>Changed</span>
                </Tooltip>
              )}
            </div>
            <div style={{ color: C.muted, fontSize: 13 }}>
              {factorLine(m.chosen)}
              {m.attention.includes('unit_mismatch') && (
                <span style={{ marginLeft: 8 }}>
                  <Badge kind="grey">unit differs</Badge>
                </span>
              )}
            </div>
          </div>
        ) : (
          <span style={{ color: C.faint }}>—</span> // 原因写在状态列，这里不重复
        ),
    },
    {
      title: 'Conf.',
      key: 'confidence',
      width: 72,
      render: (_, m) => <Mono muted>{m.confidence !== null ? percent(m.confidence) : '–'}</Mono>,
    },
    {
      title: 'Status',
      key: 'status',
      width: 140, // 12/21：原因放到第二行后不用 170；窗口 1280 时 Other options 不再被挤出卡片
      render: (_, m) => {
        const st = status(m)
        return (
          <Status tone={st.tone} weight={500} hollow={st.hollow}>
            <span style={{ display: 'flex', flexDirection: 'column' }}>
              <span>{st.text}</span>
              {st.note && <span style={{ fontSize: 12, fontWeight: 400, opacity: 0.85 }}>{st.note}</span>}
            </span>
          </Status>
        )
      },
    },
    {
      key: 'options',
      width: 150, // 10/30：固定列宽后 124 放不下 “Other options ▾”
      align: 'right',
      render: (_, m) => {
        const open = expanded.includes(m.id)
        return (
          <Button type="link" size="small" onClick={() => toggle(m.id)} aria-expanded={open} aria-label={`Options for ${nameOf(m)}`}>
            {open ? 'Hide ▴' : m.status === 'suggested' ? 'Other options ▾' : 'Change ▾'}
          </Button>
        )
      },
    },
  ]

  const reviewed = counts.done
  return (
    <div>
      {toastHolder}
      {entering && (
        <ManualFactorDrawer
          activity={activities.get(entering.activity_id)}
          onClose={() => setEntering(null)}
          onSave={(input) => saveManual(entering, input)}
        />
      )}
      <PageHeader
        title="Match & review"
        // 12/21 用户：点明表头上的匹配按钮，并按分流说明顺序
        subtitle={
          <>
            Press <span style={{ display: 'inline-block', verticalAlign: '-2px', color: C.leaf }}><Icon name="target" size={14} /></span> to match{matchRun.run !== null ? ' again' : ''}, then
            work through the groups below.
          </>
        }
        actions={
          <>
            <span style={{ color: C.muted, whiteSpace: 'nowrap' }}>
              {reviewed} of {counts.all} reviewed
            </span>
            <ContinueButton label="Continue to Results" onClick={() => go?.('results')} />
          </>
        }
      />

      {modalHolder}
      {/* 12/16：还有没匹配的活动时告诉用户在哪点（审核人不能运行，不提示） */}
      {canEdit && unmatched > 0 && !matchRun.running && (
        <CalmNote style={{ marginBottom: 14 }}>
          {unmatched} {unmatched === 1 ? 'activity has' : 'activities have'} no suggested factor yet. Press Match next to the
          Suggested factor heading in the table.
        </CalmNote>
      )}
      {counts.open > 0 && (
        <Triage
          counts={counts}
          accuracy={accuracy}
          active={filter}
          // 只勾选，不换筛选：接受完以后这一档就空了，留在原来的视图里接着审
          onSelectRoutine={() => setSelected(counts.routine.map((m) => m.id))}
          onShow={pickFilter}
        />
      )}
      <Card padding="16px 20px 8px">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginBottom: 12 }}>
          <Segmented<Filter>
            value={filter}
            onChange={pickFilter}
            // 12/21 用户：按钮有大有小不好看 → 短名字 + 一样宽，数字浅色（三档的全名在上面的分流卡里）
            options={(
              [
                ['all', 'All', counts.all],
                ['quick', 'Quick', counts.quick],
                ['compare', 'Compare', counts.compare],
                ['careful', 'Careful', counts.careful],
                ['done', 'Reviewed', counts.done],
              ] as const
            ).map(([value, name, n]) => ({
              value,
              label: (
                <span style={{ display: 'inline-flex', justifyContent: 'center', gap: 5, minWidth: 64 }}>
                  <span>{name}</span>
                  <span style={{ color: C.faint, ...NUM }}>{n}</span>
                </span>
              ),
            }))}
          />
          {/* 12/21 用户：右边的 “Lowest confidence first” 看不懂有什么用 → 去掉；三档里照旧按置信度从低到高排（Guide 里写明） */}
        </div>
        {filter === 'compare' && counts.compare > 0 && (
          <p style={{ margin: '0 0 10px', color: C.soft, fontSize: 13.5 }}>
            These rows open with the agent's three suggestions side by side: pick the one that fits, or accept the first.
          </p>
        )}

        <Table<Mapping>
          rowKey="id"
          columns={columns}
          dataSource={shown}
          pagination={false}
          size="middle"
          // 10/30：固定列宽 + 最小宽度。窗口窄时整表左右滚动，不再把 “Suggested factor” 挤成一列（原来 1024 px 时一个因子名折成 5–6 行）
          tableLayout="fixed"
          scroll={{ x: 880 }} // 12/21：1030 → 880，笔记本（窗口约 1280）上不用横向滚动
          locale={{ emptyText: 'Nothing here.' }}
          rowSelection={{
            selectedRowKeys: selected,
            onChange: (keys) => setSelected(keys as number[]),
            // 只有待审的行可以勾选（已审核的展开后改）
            getCheckboxProps: (m) => ({ disabled: m.status !== 'suggested', 'aria-label': `Select ${nameOf(m)}` }),
          }}
          expandable={{
            expandedRowKeys: expanded,
            showExpandColumn: false,
            expandedRowRender: (m) => (
              <RowOptions
                key={m.id}
                m={m}
                busy={busy === m.id}
                onAction={act}
                onSaveConversion={saveConversion}
                onRemoveConversion={dropConversion}
                onEnterFactor={setEntering}
              />
            ),
          }}
        />
        {/* 勾选后的操作条：贴在屏幕底部（往下翻着勾选也一直看得到），翻到表格末尾时停在表格下面；取消全部勾选后消失 */}
        {selected.length > 0 && (
          <div style={{ position: 'sticky', bottom: 20, zIndex: 3, display: 'flex', justifyContent: 'center', pointerEvents: 'none', padding: '12px 0 4px' }}>
            <div
              role="region"
              aria-label="Selected rows"
              style={{
                pointerEvents: 'auto',
                display: 'flex',
                alignItems: 'center',
                gap: 10,
                flexWrap: 'wrap',
                maxWidth: '100%',
                padding: '10px 16px',
                background: C.surface,
                border: `1px solid ${C.line}`,
                borderRadius: 12,
                boxShadow: '0 10px 28px -10px rgba(20,32,26,.22), 0 2px 6px rgba(20,32,26,.05)',
              }}
            >
              <span style={{ color: C.ink, fontWeight: 600, marginRight: 4 }}>{selected.length} selected</span>
              <Button type="primary" size="small" loading={bulkBusy} icon={<Icon name="check" size={15} stroke={2.2} />} onClick={acceptSelected}>
                Accept suggested factor
              </Button>
              <Button size="small" disabled={bulkBusy} onClick={noFactorSelected}>
                Mark no suitable factor
              </Button>
              <Button size="small" type="text" disabled={bulkBusy} onClick={() => setSelected([])}>
                Clear
              </Button>
              {/* 10/30：只在勾选的行里真有要先填单位换算的才提示（批量接受会跳过它们），平时操作条保持一行 */}
              {/* 宽窗口显示完整的一句；窄窗口（< 1440 px）只显示 “N will stay open ⓘ”，原因在悬停提示里，操作条保持一行 */}
              {stayOpenText && (
                <>
                  <span className="cradle-wide-only" style={{ color: C.muted, fontSize: 12.5 }}>
                    {stayOpenText}
                  </span>
                  <Tooltip title={stayOpenText}>
                    <span
                      className="cradle-narrow-only"
                      style={{ color: C.muted, fontSize: 12.5, alignItems: 'center', gap: 4, cursor: 'default' }}
                    >
                      {needConversion + noFactor} will stay open <Icon name="help" size={14} />
                    </span>
                  </Tooltip>
                </>
              )}
            </div>
          </div>
        )}
      </Card>
    </div>
  )
}

// 12/21 审核分流的汇总卡：三档并排（窄时上下排），每档 条数 · 怎么做 · 按钮 · 评估里的准确率。某档清空了写 Done，不放按钮
function Triage({
  counts,
  accuracy,
  active,
  onSelectRoutine,
  onShow,
}: {
  counts: { quick: number; compare: number; careful: number; routine: Mapping[] }
  accuracy: Record<Tier, number | null>
  active: Filter
  onSelectRoutine: () => void
  onShow: (t: Tier) => void
}) {
  const tiers: Tier[] = ['quick', 'compare', 'careful']
  const routine = counts.routine.length
  return (
    <section aria-label="Review triage" className="review-triage" style={{ ...CARD, marginBottom: 16, overflow: 'hidden' }}>
      <style>{TRIAGE_CSS}</style>
      <div className="triage-grid">
      {tiers.map((t) => {
        const n = counts[t]
        const acc = accuracy[t]
        return (
          <div key={t} className="tier" style={{ background: active === t ? C.canvas : undefined }}>
            {/* 12/21 用户：更好看 → 标题行右边放准确率（小字，悬停看意思）；大数字 + 一句短说明；按钮固定在底部 */}
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
              <Status tone={t === 'careful' ? 'attention' : 'idle'} weight={600} size={14.5} hollow={t === 'compare'}>
                <span style={{ color: C.ink }}>{TIERS[t].label}</span>
              </Status>
              {acc !== null && (
                <Tooltip title="Share of suggestions in this group that matched the expert's factor in the evaluation">
                  <span style={{ fontSize: 12, color: C.muted, whiteSpace: 'nowrap', ...NUM }}>≈ {Math.round(acc * 100)}% right</span>
                </Tooltip>
              )}
            </div>
            <div style={{ fontFamily: FONT_DISPLAY, fontSize: 30, fontWeight: 600, lineHeight: 1.15, margin: '10px 0 2px', color: n === 0 ? C.faint : C.ink, ...NUM }}>
              {n}
            </div>
            <div style={{ fontSize: 13, color: C.muted, lineHeight: 1.45, flex: 1 }}>{TIERS[t].what}</div>
            <div style={{ marginTop: 14, minHeight: 24, display: 'flex', alignItems: 'center' }}>
              {n === 0 ? (
                <Status tone="done" weight={500}>
                  Done
                </Status>
              ) : t === 'quick' ? (
                <Tooltip
                  title={
                    routine < n
                      ? `${n - routine} of them need a unit conversion first, so they are not selected`
                      : 'Ticks them in the table; then press Accept suggested factor'
                  }
                >
                  <Button size="small" disabled={routine === 0} onClick={onSelectRoutine}>
                    {routine === n ? `Select these ${n}` : `Select ${routine}`}
                  </Button>
                </Tooltip>
              ) : (
                <Button size="small" onClick={() => onShow(t)}>
                  Show these {n}
                </Button>
              )}
            </div>
          </div>
        )
      })}
      </div>
    </section>
  )
}

// 宽：三档一行，中间细线隔开；窄（< 760 px）：上下排
const TRIAGE_CSS = `
.review-triage { container-type: inline-size; }
.review-triage .triage-grid { display: grid; grid-template-columns: repeat(3, 1fr); }
.review-triage .tier { padding: 18px 24px 18px; display: flex; flex-direction: column; transition: background .15s; }
.review-triage .tier + .tier { border-left: 1px solid ${C.lineSoft}; }
@container (max-width: 760px) {
  .review-triage .triage-grid { grid-template-columns: 1fr; }
  .review-triage .tier + .tier { border-left: 0; border-top: 1px solid ${C.lineSoft}; }
}
`
