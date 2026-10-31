import { useEffect, useMemo, useState } from 'react'
import { Alert, Button, Drawer, Input, Segmented, Table, Tooltip, Typography } from 'antd'
import {
  ApiError,
  getDataQuality,
  setDataQuality,
  type ActivityQuality,
  type DataQuality,
  type DqrDimension,
  type DqrRating,
} from './api'
import { C, FONT_DISPLAY, NUM } from './theme'
import { ArrowLink, Mono } from './ui'

// 数据质量（S1，FR-17），结果页的 Data quality 标签（10/26 照用户确认的效果图）：
// 上面一排是整份研究的 5 个 DQR 维度（按每条 flow 占所选指标的比例加权，1 最好 – 5 最差）；
// 下面是算进结果的 flow，占比大的在前，每个维度一个分（4–5 用琥珀色小字，研究员改过的旁边一个绿色小点）；
// 点一条 flow 打开抽屉：每个维度一行，选 1–5，下面是规则的建议和理由；改了分必须写理由，可以一键回到建议。

const NAMES: Record<DqrDimension, string> = {
  technological: 'Technological',
  temporal: 'Temporal',
  geographical: 'Geographical',
  completeness: 'Completeness',
  reliability: 'Reliability',
}
const SHORT: Record<DqrDimension, string> = {
  technological: 'Tech.',
  temporal: 'Time',
  geographical: 'Geo.',
  completeness: 'Compl.',
  reliability: 'Reliab.',
}
const QUESTIONS: Record<DqrDimension, string> = {
  technological: 'Does the factor match the technology used?',
  temporal: 'How close is the data to the study year?',
  geographical: "Does the data come from the study's location?",
  completeness: 'Are all relevant parts included?',
  reliability: 'How was the activity data obtained?',
}
const FIRST_ROWS = 10 // 先列占比最大的几条，其余点“Show all”
const MIN_REASON = 3 // 和后端一致：改分必须写理由

const pct = (x: number) => `${(Math.round(x * 1000) / 10).toFixed(1)}%`
const needsAttention = (a: ActivityQuality, dims: DqrDimension[]) =>
  dims.some((d) => (a.ratings[d].score ?? 0) >= 4)
const edited = (a: ActivityQuality, dims: DqrDimension[]) => dims.some((d) => a.ratings[d].by === 'researcher')

// 整份研究的一个维度：分数 + 1–5 的细线和小圆点
function Dimension({ name, score, last, first }: { name: string; score: number | null; last: boolean; first: boolean }) {
  const pos = score === null ? null : ((score - 1) / 4) * 100
  return (
    <div style={{ padding: '14px 16px', borderRight: last ? undefined : `1px solid ${C.lineSoft}`, minWidth: 0 }}>
      <div style={{ fontSize: 13, color: C.soft }}>{name}</div>
      <div style={{ fontFamily: FONT_DISPLAY, fontSize: 26, fontWeight: 600, marginTop: 2, ...NUM }}>
        {score === null ? '—' : score.toFixed(1)}
      </div>
      <div style={{ position: 'relative', height: 4, background: C.lineSoft, borderRadius: 2, marginTop: 10 }}>
        {pos !== null && (
          <span
            style={{
              position: 'absolute',
              top: -3,
              left: `calc(${pos}% - 5px)`,
              width: 10,
              height: 10,
              borderRadius: '50%',
              background: C.leafSoft,
              border: '2px solid #fff',
              boxShadow: `0 0 0 1px ${C.leafSoft}`,
            }}
          />
        )}
      </div>
      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: C.faint, marginTop: 6 }}>
        <span>{first ? '1 best' : '1'}</span>
        <span>{first ? '5 worst' : '5'}</span>
      </div>
    </div>
  )
}

function ScoreCell({ r }: { r: DqrRating }) {
  if (r.score === null) return <span style={{ color: C.faint }}>—</span>
  return (
    <Tooltip title={r.by === 'researcher' ? `Edited: ${r.reason}` : r.reason}>
      {/* 表格里的数字统一用等宽字体（和热点、贡献、Raw data 表一样，10/28） */}
      <span style={{ color: r.score >= 4 ? C.amber : undefined, fontWeight: r.score >= 4 ? 600 : undefined }}>
        <Mono>{r.score}</Mono>
        {r.by === 'researcher' && (
          <span
            aria-label="edited"
            style={{ display: 'inline-block', width: 6, height: 6, borderRadius: '50%', background: C.leaf, marginLeft: 4, verticalAlign: 'middle' }}
          />
        )}
      </span>
    </Tooltip>
  )
}

// 抽屉里一个维度的草稿：edited = 用研究员的分（要写理由）；否则用规则建议
interface Draft {
  score: number | null
  reason: string
  edited: boolean
}

function FlowDrawer({
  flow,
  dims,
  shortName,
  onClose,
  onSaved,
}: {
  flow: ActivityQuality
  dims: DqrDimension[]
  shortName: string
  onClose: () => void
  onSaved: () => void
}) {
  // 打开时按现在的分建草稿（父组件用 key 让每条 flow 重新建一次）
  const [draft, setDraft] = useState<Record<string, Draft>>(() =>
    Object.fromEntries(
      dims.map((d) => {
        const r = flow.ratings[d]
        return [d, { score: r.score, reason: r.by === 'researcher' ? r.reason : '', edited: r.by === 'researcher' }]
      }),
    ),
  )
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const pick = (d: DqrDimension, score: number) => {
    const r = flow.ratings[d]
    setDraft((old) => {
      const cur = old[d]
      // 选回规则建议的分、又没写理由 → 当作没改
      const back = score === r.suggested_score && !cur.reason.trim()
      return { ...old, [d]: { ...cur, score, edited: !back } }
    })
  }
  const backToSuggestion = (d: DqrDimension) =>
    setDraft((old) => ({ ...old, [d]: { score: flow.ratings[d].suggested_score, reason: '', edited: false } }))

  // 要发给后端的改动：改了的维度发 {score, reason}；原来改过、现在回到建议的发 null
  const changes: Partial<Record<DqrDimension, { score: number; reason: string } | null>> = {}
  for (const d of dims) {
    const r = flow.ratings[d]
    const x = draft[d]
    if (!x) continue
    if (x.edited && x.score !== null) {
      if (r.by !== 'researcher' || r.score !== x.score || r.reason !== x.reason.trim()) {
        changes[d] = { score: x.score, reason: x.reason.trim() }
      }
    } else if (r.by === 'researcher') {
      changes[d] = null
    }
  }
  const missingReason = dims.some((d) => draft[d]?.edited && (draft[d].reason.trim().length < MIN_REASON))
  const nothing = Object.keys(changes).length === 0

  const save = async () => {
    setSaving(true)
    setError(null)
    try {
      await setDataQuality(flow.activity_id, changes)
      onSaved()
    } catch (e: unknown) {
      setError(e instanceof ApiError ? e.message : 'Could not save the ratings.')
    } finally {
      setSaving(false)
    }
  }

  const factor = flow.factor ? [flow.factor, flow.factor_geography].filter(Boolean).join(' · ') : 'no factor chosen yet'
  return (
    <Drawer
      open
      onClose={onClose}
      size={560}
      title={
        <div>
          <div>{flow.name}</div>
          <div style={{ fontSize: 13, fontWeight: 400, color: C.muted, marginTop: 4, lineHeight: 1.5 }}>
            {[flow.stage, flow.share !== null ? `${pct(flow.share)} of ${shortName}` : null].filter(Boolean).join(' · ')}
            <br />
            Factor: {factor}
          </div>
        </div>
      }
      footer={
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
          <Button onClick={onClose}>Cancel</Button>
          <Button type="primary" onClick={save} loading={saving} disabled={nothing || missingReason}>
            Save
          </Button>
        </div>
      }
      destroyOnHidden
    >
      {error && <Alert type="error" showIcon title={error} style={{ marginBottom: 12 }} />}
      {dims.map((d) => {
        const r = flow.ratings[d]
        const x = draft[d]
        if (!x) return null
        const suggestion = `Suggested ${r.suggested_score ?? '—'} · ${r.suggested_reason}`
        return (
          <div key={d} style={{ padding: '14px 0', borderBottom: `1px solid ${C.lineSoft}` }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
              <div>
                <div style={{ fontWeight: 600, fontSize: 14.5 }}>
                  {NAMES[d]}
                  {x.edited && (
                    <span style={{ fontSize: 12, fontWeight: 500, color: C.leaf, background: C.leafTint, borderRadius: 6, padding: '2px 7px', marginLeft: 8 }}>
                      Edited
                    </span>
                  )}
                </div>
                <div style={{ fontSize: 12.5, color: C.muted, marginTop: 2 }}>{QUESTIONS[d]}</div>
              </div>
              <Segmented<number>
                aria-label={NAMES[d]}
                value={x.score ?? undefined}
                onChange={(v) => pick(d, v)}
                options={[1, 2, 3, 4, 5].map((n) => ({ value: n, label: String(n) }))}
              />
            </div>
            {x.edited ? (
              <>
                <Input.TextArea
                  aria-label={`Reason for ${NAMES[d]}`}
                  value={x.reason}
                  onChange={(e) => {
                    const reason = e.target.value
                    setDraft((old) => ({ ...old, [d]: { ...old[d], reason } }))
                  }}
                  placeholder="Why this score? (required)"
                  autoSize={{ minRows: 2, maxRows: 4 }}
                  maxLength={500}
                  style={{ marginTop: 10 }}
                />
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 16, marginTop: 8, fontSize: 13 }}>
                  <span style={{ color: C.muted }}>{suggestion}</span>
                  <Typography.Link onClick={() => backToSuggestion(d)} style={{ whiteSpace: 'nowrap', fontSize: 13 }}>
                    Use suggestion
                  </Typography.Link>
                </div>
              </>
            ) : (
              <div style={{ fontSize: 13, color: C.soft, marginTop: 10, background: C.canvas, borderRadius: 8, padding: '8px 10px' }}>
                <span style={{ color: C.muted }}>Suggested {r.suggested_score ?? '—'} · </span>
                {r.suggested_reason}
              </div>
            )}
          </div>
        )
      })}
    </Drawer>
  )
}

type Filter = 'all' | 'attention' | 'edited'

interface Props {
  datapointId: number
  category: string
  shortName: string
}

export default function DataQualityPanel({ datapointId, category, shortName }: Props) {
  const [data, setData] = useState<DataQuality | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [filter, setFilter] = useState<Filter>('all')
  const [showAll, setShowAll] = useState(false)
  const [open, setOpen] = useState<number | null>(null)
  const [version, setVersion] = useState(0) // 保存后 +1 → 重新读取

  useEffect(() => {
    let active = true
    getDataQuality(datapointId, category)
      .then((d) => active && setData(d))
      .catch((e: unknown) => active && setError(e instanceof ApiError ? e.message : 'Could not load the data quality.'))
    return () => {
      active = false
    }
  }, [datapointId, category, version])

  const dims = data?.dimensions ?? []
  // 只列算进结果的 flow（有占比），占比大的在前
  const rated = useMemo(
    () => (data ? data.activities.filter((a) => a.share !== null).sort((a, b) => Math.abs(b.share ?? 0) - Math.abs(a.share ?? 0)) : []),
    [data],
  )

  if (error) return <Alert type="error" showIcon title={error} style={{ marginBottom: 16 }} />
  if (!data) return null
  if (!data.summary) {
    return <Typography.Paragraph type="secondary">{data.note}</Typography.Paragraph>
  }

  const attention = rated.filter((a) => needsAttention(a, dims))
  const changed = rated.filter((a) => edited(a, dims))
  const list = filter === 'attention' ? attention : filter === 'edited' ? changed : rated
  const shown = showAll || filter !== 'all' ? list : list.slice(0, FIRST_ROWS)
  const flows = data.summary.dimensions.completeness?.flows ?? rated.length
  const current = rated.find((a) => a.activity_id === open) ?? null

  return (
    <div>
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: `repeat(${dims.length}, minmax(0, 1fr))`,
          border: `1px solid ${C.lineSoft}`,
          borderRadius: 12,
          overflow: 'hidden',
        }}
      >
        {dims.map((d, i) => (
          <Dimension
            key={d}
            name={NAMES[d]}
            score={data.summary!.dimensions[d]?.score ?? null}
            first={i === 0}
            last={i === dims.length - 1}
          />
        ))}
      </div>
      <div style={{ fontSize: 13, color: C.muted, margin: '12px 2px 16px' }}>
        Weighted by each flow&apos;s share of {shortName} · {flows} of {data.activities.length} flows rated · scores are
        suggested from the factor and the data source; click a flow to change them.
      </div>

      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
        <span style={{ fontSize: 13, color: C.muted }}>Largest flows first</span>
        <Segmented<Filter>
          value={filter}
          onChange={setFilter}
          options={[
            { value: 'all', label: 'All flows' },
            { value: 'attention', label: `Score 4–5 (${attention.length})` },
            { value: 'edited', label: `Edited (${changed.length})` },
          ]}
        />
      </div>

      <Table<ActivityQuality>
        size="small"
        rowKey="activity_id"
        pagination={false}
        dataSource={shown}
        locale={{ emptyText: filter === 'edited' ? 'No ratings edited yet.' : 'No flows here.' }}
        onRow={(a) => ({ onClick: () => setOpen(a.activity_id), style: { cursor: 'pointer' } })}
        columns={[
          {
            title: 'Flow',
            render: (_, a) => (
              <div>
                <span style={{ color: C.ink }}>{a.name}</span>
                <div style={{ fontSize: 12.5, color: C.muted, marginTop: 2 }}>
                  {[a.stage, a.factor ? `${a.factor}${a.factor_geography ? ` (${a.factor_geography})` : ''}` : null]
                    .filter(Boolean)
                    .join(' · ')}
                </div>
              </div>
            ),
          },
          {
            title: 'Share',
            align: 'right',
            width: 100,
            render: (_, a) => <Mono>{a.share === null ? '—' : pct(a.share)}</Mono>,
          },
          ...dims.map((d) => ({
            title: SHORT[d],
            key: d,
            align: 'center' as const,
            width: 76,
            render: (_: unknown, a: ActivityQuality) => <ScoreCell r={a.ratings[d]} />,
          })),
        ]}
      />
      {filter === 'all' && !showAll && list.length > FIRST_ROWS && (
        <div style={{ marginTop: 14 }}>
          <ArrowLink onClick={() => setShowAll(true)}>Show all {list.length} rated flows</ArrowLink>
        </div>
      )}

      {current && (
        <FlowDrawer
          key={`${current.activity_id}-${version}`}
          flow={current}
          dims={dims}
          shortName={shortName}
          onClose={() => setOpen(null)}
          onSaved={() => {
            setOpen(null)
            setVersion((v) => v + 1)
          }}
        />
      )}
    </div>
  )
}
