import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Alert,
  Button,
  Collapse,
  Drawer,
  Empty,
  Input,
  InputNumber,
  List,
  Popover,
  Segmented,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
  message,
} from 'antd'
import type { TableColumnsType } from 'antd'
import {
  confirmMappings,
  getAuditLog,
  listActivities,
  listMappings,
  removeConversion,
  reviewMapping,
  searchFactors,
  setConversion,
  type Activity,
  type Attention,
  type AuditEntry,
  type Datapoint,
  type Factor,
  type Mapping,
  type ReviewAction,
} from './api'
import { formatCell } from './format'

// ③ 审核页（#9，Detailed Design 第 4 节第 2 页）：每条活动一行——活动 / Agent 选的因子（置信度、理由）/ 单位。
// 需要注意的行（没给出建议、没有合适因子、置信度低、单位不同）浅橙色底、排在最前；
// 常规的行勾选后一起确认；点 Change 可以换 Top-3 里的另一个、搜因子库、或标“没有合适因子”。
// 每个操作后端都会写审计日志，页面底部可以查看。

const LOW_CONFIDENCE = 0.9 // 和后端 app/api/mappings.py 一致

const ATTENTION_TEXT: Record<Attention, string> = {
  no_suggestion: 'The request failed: choose a factor or run the matching again',
  no_suitable_factor: 'The agent found no suitable factor: confirm it or search the library',
  low_confidence: `Confidence below ${LOW_CONFIDENCE * 100}%: check the factor`,
  unit_mismatch: 'The factor uses a different unit: add a conversion',
}

const ACTION_TEXT: Record<string, string> = {
  accept: 'Accepted',
  batch_accept: 'Accepted (batch)',
  choose: 'Chose a factor',
  no_suitable: 'No suitable factor',
  reopen: 'Reopened',
  set_category: 'Changed category',
  set_conversion: 'Set unit conversion',
  remove_conversion: 'Removed conversion',
}

const canAccept = (m: Mapping) => m.chosen !== null || m.no_suitable_factor
const unitOf = (a?: Activity) => a?.std_unit ?? a?.unit ?? null
const percent = (x: number) => `${Math.round(x * 100)}%`

// 一个因子的简短说明：单位 · 地区 · 来源
function factorMeta(f: Factor) {
  return [f.unit, f.geography, f.source].filter(Boolean).join(' · ')
}

function StatusTag({ m }: { m: Mapping }) {
  if (m.status === 'approved') return <Tag color="green">Approved</Tag>
  if (m.status === 'rejected') return <Tag color="default">No factor</Tag>
  return <Tag color="blue">To review</Tag>
}

function FactorCell({ m }: { m: Mapping }) {
  if (m.no_suggestion && !m.chosen) return <Tag color="red">No suggestion</Tag>
  if (!m.chosen) return <Tag color="orange">No suitable factor</Tag>
  const reason = m.suggestions.find((s) => s.factor.id === m.chosen?.id)?.reason
  return (
    <div style={{ minWidth: 0 }}>
      <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
        <Typography.Text ellipsis={{ tooltip: m.chosen.name }} style={{ flex: '0 1 auto' }}>
          {m.chosen.name}
        </Typography.Text>
        {m.confidence !== null && (
          <Tag color={m.confidence < LOW_CONFIDENCE ? 'orange' : undefined} style={{ marginInlineEnd: 0 }}>
            {percent(m.confidence)}
          </Tag>
        )}
        {m.changed_from_agent && (
          <Tooltip title="Different from the agent's first choice">
            <Tag style={{ marginInlineEnd: 0 }}>Changed</Tag>
          </Tooltip>
        )}
      </div>
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        {factorMeta(m.chosen)}
      </Typography.Text>
      {reason && (
        <Typography.Paragraph
          type="secondary"
          style={{ fontSize: 12, margin: 0 }}
          ellipsis={{ rows: 2, tooltip: reason }}
        >
          {reason}
        </Typography.Paragraph>
      )}
    </div>
  )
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

// 单位列：单位相同 → 直接显示；同一种量 → 按定义自动换算；不同的量 → 研究员填的换算，或提示去填
function UnitCell({
  m,
  onSave,
  onRemove,
}: {
  m: Mapping
  onSave: (m: Mapping, factor: number, source: string) => Promise<boolean>
  onRemove: (m: Mapping) => Promise<boolean>
}) {
  if (!m.chosen) return <Typography.Text type="secondary">{m.unit ?? '—'}</Typography.Text>
  if (m.unit === m.chosen.unit) return <span>{m.unit}</span>
  const converted =
    m.converted_quantity !== null ? (
      <div>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          = {formatCell(m.converted_quantity)} {m.chosen.unit}
        </Typography.Text>
      </div>
    ) : null
  if (m.conversion) {
    const c = m.conversion
    return (
      <div>
        <Tooltip title={c.source}>
          <span>
            {c.from_unit} → {c.to_unit} × {formatCell(c.factor)}
          </span>
        </Tooltip>
        {converted}
        {c.automatic ? (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            by unit definition
          </Typography.Text>
        ) : (
          <ConversionEditor m={m} label="Edit conversion" onSave={onSave} onRemove={onRemove} />
        )}
      </div>
    )
  }
  return (
    <div>
      <Tag color="orange">
        {m.unit ?? '?'} → {m.chosen.unit}
      </Tag>
      <div>
        <ConversionEditor m={m} label="Add conversion" onSave={onSave} onRemove={onRemove} />
      </div>
    </div>
  )
}

// 改选因子的抽屉：Agent 的 Top-3、搜索因子库、“没有合适因子”
function ChangeDrawer({
  mapping,
  activity,
  onClose,
  onAction,
}: {
  mapping: Mapping | null
  activity?: Activity
  onClose: () => void
  onAction: (m: Mapping, action: ReviewAction, factor?: Factor) => Promise<void>
}) {
  const [results, setResults] = useState<Factor[] | null>(null)
  const [searching, setSearching] = useState(false)
  const [searchError, setSearchError] = useState<string | null>(null)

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

  const pickButton = (f: Factor) =>
    mapping?.chosen?.id === f.id && mapping.status === 'approved' ? (
      <Tag color="green">Current</Tag>
    ) : (
      <Button size="small" onClick={() => mapping && onAction(mapping, 'choose', f)}>
        Use this
      </Button>
    )

  return (
    <Drawer
      open={mapping !== null}
      onClose={onClose}
      size={560}
      title={activity?.name ?? 'Change factor'}
      destroyOnHidden // 关掉再打开时搜索框和结果清空
    >
      {mapping && (
        <Space orientation="vertical" size="large" style={{ width: '100%' }}>
          <Typography.Text type="secondary">
            {formatCell(activity?.std_quantity ?? activity?.quantity ?? null)} {unitOf(activity) ?? ''}
            {activity?.stage ? ` · ${activity.stage}` : ''}
          </Typography.Text>

          <div>
            <Typography.Title level={5}>Agent's suggestions</Typography.Title>
            {mapping.suggestions.length === 0 ? (
              <Typography.Text type="secondary">
                {mapping.no_suggestion ? 'The request failed; no suggestions.' : 'No suitable factor among the candidates.'}
              </Typography.Text>
            ) : (
              <List
                size="small"
                dataSource={mapping.suggestions}
                renderItem={(s) => (
                  <List.Item extra={pickButton(s.factor)}>
                    <List.Item.Meta
                      title={
                        <span>
                          {s.rank}. {s.factor.name} <Tag>{percent(s.confidence)}</Tag>
                        </span>
                      }
                      description={
                        <>
                          <div>{factorMeta(s.factor)}</div>
                          <div>{s.reason}</div>
                        </>
                      }
                    />
                  </List.Item>
                )}
              />
            )}
          </div>

          <div>
            <Typography.Title level={5}>Search the factor library</Typography.Title>
            <Input.Search
              placeholder="Words in the factor name, or a code such as S0299"
              enterButton="Search"
              loading={searching}
              onSearch={search}
              aria-label="Search the factor library"
            />
            {searchError && <Alert style={{ marginTop: 8 }} type="error" title={searchError} showIcon />}
            {results !== null && (
              <List
                size="small"
                style={{ marginTop: 8 }}
                locale={{ emptyText: 'No factor contains all of these words.' }}
                dataSource={results}
                renderItem={(f) => (
                  <List.Item extra={pickButton(f)}>
                    <List.Item.Meta title={f.name} description={`${f.code} · ${factorMeta(f)}`} />
                  </List.Item>
                )}
              />
            )}
          </div>

          <div>
            <Typography.Title level={5}>None of these fits</Typography.Title>
            <Button onClick={() => onAction(mapping, 'no_suitable')} disabled={mapping.status === 'rejected'}>
              Mark as no suitable factor
            </Button>
          </div>
        </Space>
      )}
    </Drawer>
  )
}

function changeText(e: AuditEntry) {
  if (e.entity === 'activity') {
    return `${e.before?.category ?? '—'} → ${e.after?.category ?? '—'}`
  }
  if (e.action === 'reopen') return 'Back to review'
  const before = e.before?.chosen_factor as string | null
  const after = (e.after?.chosen_factor as string | null) ?? 'No suitable factor'
  return before && before !== after && e.action === 'choose' ? `${before} → ${after}` : after
}

function AuditLog({ datapointId, version }: { datapointId: number; version: number }) {
  const [entries, setEntries] = useState<AuditEntry[] | null>(null)
  useEffect(() => {
    getAuditLog(datapointId)
      .then(setEntries)
      .catch(() => setEntries([]))
  }, [datapointId, version])
  return (
    <Table<AuditEntry>
      size="small"
      rowKey="id"
      loading={entries === null}
      dataSource={entries ? [...entries].reverse() : []} // 最新的在上面
      pagination={{ pageSize: 20, hideOnSinglePage: true }}
      locale={{ emptyText: 'No decisions yet.' }}
      columns={[
        { title: 'Time', dataIndex: 'at', width: 170, render: (t: string) => new Date(t).toLocaleString() },
        { title: 'Activity', dataIndex: 'activity', ellipsis: true },
        { title: 'Action', dataIndex: 'action', width: 150, render: (a: string) => ACTION_TEXT[a] ?? a },
        { title: 'Change', key: 'change', ellipsis: true, render: (_: unknown, e) => changeText(e) },
        { title: 'By', dataIndex: 'actor', width: 100 },
      ]}
    />
  )
}

type Filter = 'attention' | 'open' | 'all'

interface Props {
  datapoint: Datapoint | null
  focusActivityId?: number | null // 从结果页跳过来：定位并高亮这条活动
}

const PAGE_SIZE = 50

export default function ReviewPage({ datapoint, focusActivityId = null }: Props) {
  const [activities, setActivities] = useState<Map<number, Activity>>(new Map())
  const [mappings, setMappings] = useState<Mapping[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [filter, setFilter] = useState<Filter>('all')
  const [selected, setSelected] = useState<number[]>([])
  const [page, setPage] = useState(1)
  const [editing, setEditing] = useState<Mapping | null>(null)
  const [busy, setBusy] = useState<number | null>(null) // 正在保存的行
  const [confirming, setConfirming] = useState(false)
  const [auditVersion, setAuditVersion] = useState(0) // 每次改动加 1 → 审计日志重新读
  const [toast, toastHolder] = message.useMessage()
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
        // 从结果页跳过来：直接翻到这条活动所在的那一页（筛选是 All，顺序和 rows 一致）
        const index = r.rows.findIndex((m) => m.activity_id === focusActivityId)
        if (index >= 0) setPage(Math.floor(index / PAGE_SIZE) + 1)
      })
      .catch((e) => active && setError((e as Error).message))
    return () => {
      active = false
    }
  }, [id, fetchAll, focusActivityId])

  // 从结果页跳过来：滚动到这条活动（页码在读数据时已经翻好）
  const focusMapping = mappings?.find((m) => m.activity_id === focusActivityId)
  useEffect(() => {
    if (!focusMapping) return
    const timer = setTimeout(() => {
      document.querySelector(`tr[data-row-key="${focusMapping.id}"]`)?.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
    }, 50)
    return () => clearTimeout(timer)
  }, [focusMapping])

  const counts = useMemo(() => {
    const rows = mappings ?? []
    return {
      attention: rows.filter((m) => m.attention.length > 0).length,
      open: rows.filter((m) => m.status === 'suggested').length,
      all: rows.length,
    }
  }, [mappings])

  if (!datapoint) {
    return <Empty style={{ marginTop: 48 }} description="Select a datapoint above to review its factors." />
  }
  if (error) return <Alert style={{ marginTop: 24 }} type="error" title={error} showIcon />
  if (mappings === null) return <Typography.Paragraph style={{ marginTop: 24 }}>Loading…</Typography.Paragraph>
  if (mappings.length === 0) {
    return (
      <Empty
        style={{ marginTop: 48 }}
        description="No suggested factors yet. Import a matrix and run “Match emission factors” on the Upload page first."
      />
    )
  }

  const nameOf = (m: Mapping) => activities.get(m.activity_id)?.name ?? `Activity ${m.activity_id}`

  // 一行改完：用后端返回的新行替换旧行（位置不变，免得刚改的行跳走）
  const act = async (m: Mapping, action: ReviewAction, factor?: Factor) => {
    setBusy(m.id)
    try {
      const updated = await reviewMapping(m.id, action, factor?.id)
      setMappings((rows) => rows?.map((r) => (r.id === m.id ? updated : r)) ?? null)
      setSelected((keys) => keys.filter((k) => k !== m.id))
      setEditing(null)
      setAuditVersion((v) => v + 1)
      const what =
        action === 'reopen'
          ? 'back to review'
          : action === 'no_suitable' || !updated.chosen
            ? 'no suitable factor'
            : updated.chosen.name
      toast.success(`Saved: ${nameOf(m)} → ${what}`)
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
      setAuditVersion((v) => v + 1)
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
      setAuditVersion((v) => v + 1)
      toast.success(`Removed the conversion for ${nameOf(m)}`)
      return true
    } catch (e) {
      toast.error((e as Error).message)
      return false
    }
  }

  const confirmSelected = async () => {
    setConfirming(true)
    try {
      const r = await confirmMappings(datapoint.id, selected)
      setSelected([])
      const fresh = await fetchAll(datapoint.id)
      setActivities(fresh.activities)
      setMappings(fresh.rows)
      setAuditVersion((v) => v + 1)
      toast.success(
        `Confirmed ${r.confirmed} ${r.confirmed === 1 ? 'row' : 'rows'}` +
          (r.skipped.length ? `; ${r.skipped.length} skipped (already reviewed or nothing to accept)` : ''),
      )
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setConfirming(false)
    }
  }

  const shown = mappings.filter((m) =>
    filter === 'attention' ? m.attention.length > 0 : filter === 'open' ? m.status === 'suggested' : true,
  )

  const columns: TableColumnsType<Mapping> = [
    {
      title: 'Activity',
      key: 'activity',
      width: 240,
      render: (_: unknown, m) => {
        const a = activities.get(m.activity_id)
        return (
          <div style={{ minWidth: 0 }}>
            <Typography.Text ellipsis={{ tooltip: nameOf(m) }}>{nameOf(m)}</Typography.Text>
            <div>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {formatCell(a?.std_quantity ?? a?.quantity ?? null)} {unitOf(a) ?? ''}
                {a?.stage ? ` · ${a.stage}` : ''}
              </Typography.Text>
            </div>
            {m.attention.length > 0 && (
              <Typography.Text style={{ fontSize: 12, color: '#ad6800' }}>
                {m.attention.map((r) => ATTENTION_TEXT[r]).join('; ')}
              </Typography.Text>
            )}
          </div>
        )
      },
    },
    {
      title: 'Factor',
      key: 'factor',
      width: 290,
      sorter: (x, y) => (x.confidence ?? -1) - (y.confidence ?? -1),
      showSorterTooltip: { title: 'Sort by confidence' },
      render: (_: unknown, m) => <FactorCell m={m} />,
    },
    {
      title: 'Unit',
      key: 'unit',
      width: 170,
      render: (_: unknown, m) => <UnitCell m={m} onSave={saveConversion} onRemove={dropConversion} />,
    },
    { title: 'Status', key: 'status', width: 110, render: (_: unknown, m) => <StatusTag m={m} /> },
    {
      title: '',
      key: 'actions',
      width: 190,
      render: (_: unknown, m) => (
        <Space size={4}>
          {m.status === 'suggested' ? (
            <Tooltip
              title={
                !canAccept(m)
                  ? 'Nothing to accept: choose a factor first'
                  : m.chosen
                    ? undefined
                    : 'Confirm that no factor in the library fits this activity'
              }
            >
              <Button
                size="small"
                type="primary"
                ghost
                disabled={!canAccept(m)}
                loading={busy === m.id}
                onClick={() => act(m, 'accept')}
              >
                {m.chosen || !canAccept(m) ? 'Accept' : 'Confirm none'}
              </Button>
            </Tooltip>
          ) : (
            <Button size="small" loading={busy === m.id} onClick={() => act(m, 'reopen')}>
              Undo
            </Button>
          )}
          <Button size="small" onClick={() => setEditing(m)}>
            Change
          </Button>
        </Space>
      ),
    },
  ]

  return (
    <div style={{ marginTop: 24 }}>
      {toastHolder}
      {/* 需要注意的行：浅橙色底（td 自己有背景色，要设在 td 上才看得到） */}
      <style>
        {'.review-attention > td { background: #fffaf0 !important; }' +
          '.review-focus > td { background: #eaf4ee !important; border-top: 2px solid #3a7d5c !important; border-bottom: 2px solid #3a7d5c !important; }'}
      </style>
      <Space style={{ marginBottom: 12, justifyContent: 'space-between', width: '100%' }} wrap>
        <Segmented<Filter>
          value={filter}
          onChange={(f) => {
            setFilter(f)
            setPage(1)
          }}
          options={[
            { value: 'all', label: `All (${counts.all})` },
            { value: 'open', label: `To review (${counts.open})` },
            { value: 'attention', label: `Needs attention (${counts.attention})` },
          ]}
        />
        <Typography.Text type="secondary">
          Rows that need attention come first. Tick the routine ones and confirm them together.
        </Typography.Text>
      </Space>
      <Table<Mapping>
        size="small"
        bordered
        rowKey="id"
        columns={columns}
        dataSource={shown}
        rowClassName={(m) =>
          m.id === focusMapping?.id ? 'review-focus' : m.attention.length > 0 ? 'review-attention' : ''
        }
        rowSelection={{
          selectedRowKeys: selected,
          onChange: (keys) => setSelected(keys as number[]),
          getCheckboxProps: (m) => ({
            disabled: m.status !== 'suggested' || !canAccept(m),
            'aria-label': `Select ${nameOf(m)}`,
          }),
        }}
        tableLayout="fixed"
        scroll={{ x: 48 + columns.reduce((sum, c) => sum + (Number(c.width) || 0), 0) }}
        pagination={{ pageSize: PAGE_SIZE, hideOnSinglePage: true, current: page, onChange: setPage }}
      />
      {/* 固定在页面底部：批量确认（线框图里的 Confirm selected） */}
      <div
        style={{
          position: 'sticky',
          bottom: 0,
          background: '#fff',
          borderTop: '1px solid #e5e5e5',
          padding: '10px 0',
          display: 'flex',
          justifyContent: 'flex-end',
          alignItems: 'center',
          gap: 12,
          zIndex: 2,
        }}
      >
        <Typography.Text type="secondary">
          {counts.open} to review · {counts.all - counts.open} reviewed
        </Typography.Text>
        <Button type="primary" disabled={selected.length === 0} loading={confirming} onClick={confirmSelected}>
          Confirm selected ({selected.length})
        </Button>
      </div>
      <Collapse
        style={{ marginTop: 16 }}
        items={[
          {
            key: 'audit',
            label: 'Audit log',
            children: <AuditLog datapointId={datapoint.id} version={auditVersion} />,
          },
        ]}
      />
      <ChangeDrawer
        mapping={editing}
        activity={editing ? activities.get(editing.activity_id) : undefined}
        onClose={() => setEditing(null)}
        onAction={act}
      />
    </div>
  )
}
