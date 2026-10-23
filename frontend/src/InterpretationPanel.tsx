import { useEffect, useState } from 'react'
import { Alert, Segmented, Table, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { ApiError, getInterpretation, type FlowRef, type Hotspot, type Interpretation, type MissingReason } from './api'
import { categoryLabel, formatImpact, MISSING_TEXT } from './format'
import { C } from './theme'
import { Bar, Mono, SectionLabel } from './ui'

// ④ Interpretation（M6，#19；10/23 照“舒适版”效果图）。结果页 Analysis 卡片里的三个视图：
// hotspots —— 左边 阶段 × 类别（同专家 Hotspot sheet，底色深浅 = 占比），右边各类别占比条；
// contributors —— 贡献最大的 flow；completeness —— 算不出的 flow（点名字跳过去处理）。
// scale：整页统一的单位倍数（kg 太大时显示 t），由结果页给。

type Tier = 'tier1' | 'tier2'
export type View = 'hotspots' | 'contributors' | 'completeness'

// 完整性面板里各原因的顺序和“去哪里处理”：没匹配的去导入页跑匹配，其余去审核页
const REASONS: MissingReason[] = [
  'not_matched',
  'not_reviewed',
  'no_suitable_factor',
  'unit_mismatch',
  'no_quantity',
  'no_value',
]
export type FixStep = 'upload' | 'review'
const fixStep = (r: MissingReason): FixStep => (r === 'not_matched' ? 'upload' : 'review')

const pct = (x: number) => `${Math.round(x * 1000) / 10}%`
const pct0 = (x: number) => `${Math.round(x * 100)}%`

// 类别占比条的颜色：同一种绿，由深到浅
const SHADES = ['#4E9A74', '#8CC3A6', '#BFDCCB', '#DCEDE3', '#E9F2ED']

interface Props {
  datapointId: number
  category: string
  shortName: string // 如 GWP100
  onOpenFlow?: (activityId: number, step: FixStep) => void
  show?: View
  scale?: { factor: number; unit: string }
}

interface HotspotRow {
  key: string
  category: string
  values: Record<string, number>
  total: number
}

function hotspotRows(hotspot: Hotspot): { rows: HotspotRow[]; stages: string[] } {
  const rows: HotspotRow[] = hotspot.categories.map((c) => {
    const values: Record<string, number> = {}
    for (const cell of hotspot.cells) if (cell.category === c) values[cell.stage] = cell.value
    return { key: c, category: c, values, total: Object.values(values).reduce((a, b) => a + b, 0) }
  })
  const stages = hotspot.stages.filter((s) => rows.some((r) => r.values[s] !== undefined))
  return { rows: rows.sort((a, b) => b.total - a.total), stages }
}

function HotspotTable({ rows, stages, total, k }: { rows: HotspotRow[]; stages: string[]; total: number; k: number }) {
  // 格子底色深浅 = 占总量的比例（最深也只是浅绿，字一直是深色）
  const shade = (v: number | undefined) =>
    v && total ? { background: `rgba(31, 107, 78, ${Math.min(0.04 + (v / total) * 0.26, 0.28).toFixed(3)})` } : undefined
  const columns: TableColumnsType<HotspotRow> = [
    { title: 'Category', dataIndex: 'category', fixed: 'left', width: 190, render: (c: string) => <span style={{ fontWeight: 500 }}>{categoryLabel(c)}</span> },
    ...stages.map((s) => ({
      title: s,
      key: s,
      align: 'right' as const,
      width: 130,
      ellipsis: { showTitle: true },
      onCell: (r: HotspotRow) => ({ style: shade(r.values[s]) }),
      render: (_: unknown, r: HotspotRow) => <Mono>{r.values[s] === undefined ? '–' : formatImpact(r.values[s] * k)}</Mono>,
    })),
    {
      title: 'Total',
      key: 'total',
      align: 'right',
      width: 120,
      render: (_, r) => (
        <span style={{ whiteSpace: 'nowrap' }}>
          <Mono style={{ fontWeight: 600 }}>{formatImpact(r.total * k)}</Mono>{' '}
          <Mono muted style={{ fontSize: 12 }}>
            {total ? pct0(r.total / total) : ''}
          </Mono>
        </span>
      ),
    },
  ]
  return (
    <Table<HotspotRow>
      rowKey="key"
      columns={columns}
      dataSource={rows}
      pagination={false}
      scroll={{ x: 190 + 130 * stages.length + 120 }}
    />
  )
}

export default function InterpretationPanel({
  datapointId,
  category,
  shortName,
  onOpenFlow,
  show = 'hotspots',
  scale = { factor: 1, unit: '' },
}: Props) {
  const [data, setData] = useState<Interpretation | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [tier, setTier] = useState<Tier>('tier1')

  useEffect(() => {
    let active = true
    getInterpretation(datapointId, category)
      .then((d) => active && setData(d))
      .catch((e: unknown) => active && setError(e instanceof ApiError ? e.message : 'Could not load the interpretation.'))
    return () => {
      active = false
    }
  }, [datapointId, category])

  if (error) return <Alert type="error" showIcon title={error} style={{ marginBottom: 16 }} />
  if (!data || data.category !== category) return null

  const k = scale.factor
  const unit = scale.unit || data.unit
  const link = (f: FlowRef, step: FixStep) =>
    onOpenFlow ? (
      <Typography.Link onClick={() => onOpenFlow(f.activity_id, step)}>{f.name}</Typography.Link>
    ) : (
      f.name
    )

  if (show === 'hotspots') {
    const { rows, stages } = hotspotRows(data[tier])
    if (rows.length === 0) {
      return <p style={{ color: C.muted, margin: 0 }}>Nothing is counted yet: accept factors on the Review page first.</p>
    }
    return (
      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1.4fr) minmax(0, 1fr)', gap: 28 }}>
        <div style={{ minWidth: 0 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, marginBottom: 10 }}>
            <SectionLabel style={{ margin: 0 }}>
              Hotspots — {shortName} by stage and category{' '}
              <span style={{ color: C.muted, fontWeight: 400 }}>{unit} / FU</span>
            </SectionLabel>
            <Segmented<Tier>
              size="small"
              value={tier}
              onChange={setTier}
              options={[
                { value: 'tier1', label: 'Tier 1' },
                { value: 'tier2', label: 'Tier 2' },
              ]}
            />
          </div>
          <HotspotTable rows={rows} stages={stages} total={data.total} k={k} />
        </div>
        <div style={{ minWidth: 0 }}>
          <SectionLabel>Share by category</SectionLabel>
          <div style={{ display: 'flex', height: 14, borderRadius: 7, overflow: 'hidden', gap: 2, margin: '6px 0 14px' }}>
            {rows.map((r, i) => (
              <span key={r.key} style={{ flex: Math.max(r.total, 0), background: SHADES[Math.min(i, SHADES.length - 1)] }} />
            ))}
          </div>
          {rows.map((r, i) => (
            <div
              key={r.key}
              style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '8px 0', borderBottom: `1px solid ${C.lineSoft}` }}
            >
              <span style={{ width: 10, height: 10, borderRadius: 3, background: SHADES[Math.min(i, SHADES.length - 1)], flex: 'none' }} />
              <span style={{ flex: 1, minWidth: 0 }}>{categoryLabel(r.category)}</span>
              <Mono>{formatImpact(r.total * k)}</Mono>
              <Mono muted style={{ width: 44, textAlign: 'right', fontSize: 12.5 }}>
                {data.total ? pct0(r.total / data.total) : ''}
              </Mono>
            </div>
          ))}
        </div>
      </div>
    )
  }

  if (show === 'contributors') {
    return (
      <div>
        <SectionLabel>
          Top contributors <span style={{ color: C.muted, fontWeight: 400 }}>{unit} / FU</span>
        </SectionLabel>
        {data.top_contributors.length === 0 ? (
          <p style={{ color: C.muted, margin: 0 }}>Nothing is counted yet.</p>
        ) : (
          <div role="list" aria-label="Top contributors">
            {data.top_contributors.map((c, i) => (
              <div
                role="listitem"
                key={c.activity_id}
                style={{
                  display: 'grid',
                  gridTemplateColumns: '28px minmax(0, 1.2fr) minmax(0, 1fr) 90px 60px',
                  gap: 14,
                  alignItems: 'center',
                  padding: '10px 0',
                  borderBottom: `1px solid ${C.lineSoft}`,
                }}
              >
                <Mono muted>{i + 1}</Mono>
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontWeight: 500 }}>{link(c, 'review')}</div>
                  <div style={{ color: C.muted, fontSize: 13 }}>
                    {c.stage} · {c.category ? categoryLabel(c.category) : 'Unclassified'}
                  </div>
                </div>
                <Bar share={c.share} color={i === 0 ? C.leafSoft : C.leafPale} />
                <Mono style={{ textAlign: 'right' }}>{formatImpact(c.value * k)}</Mono>
                <Mono muted style={{ textAlign: 'right' }}>
                  {pct(c.share)}
                </Mono>
              </div>
            ))}
          </div>
        )}
      </div>
    )
  }

  // completeness
  const missingTotal = REASONS.reduce((n, r) => n + (data.missing[r]?.length ?? 0), 0)
  return (
    <div>
      <SectionLabel>Coverage by impact category</SectionLabel>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))', gap: '10px 32px', marginBottom: 22 }}>
        {data.coverage.map((c) => (
          <div key={c.code}>
            <div style={{ color: C.soft, fontSize: 14, marginBottom: 6 }}>
              {c.name}: {c.coverage.with_value} of {c.coverage.flows} flows ({Math.round(c.coverage.share * 100)}%)
            </div>
            <Bar share={c.coverage.share} height={6} />
          </div>
        ))}
      </div>
      {missingTotal === 0 ? (
        <p style={{ color: C.leaf, margin: 0 }}>Every flow has a {shortName} value.</p>
      ) : (
        REASONS.filter((r) => data.missing[r]?.length).map((r) => (
          <div key={r} style={{ marginBottom: 20 }}>
            <div style={{ paddingBottom: 6, borderBottom: `1px solid ${C.lineSoft}`, marginBottom: 6 }}>
              <span style={{ fontWeight: 600 }}>
                {data.missing[r]!.length} {MISSING_TEXT[r]}
              </span>
              <span style={{ color: C.muted }}>
                {' '}
                —{' '}
                {r === 'not_matched'
                  ? 'run the matching in Inventory'
                  : r === 'no_value'
                    ? 'the factor has no value for this category'
                    : 'fix in Review'}
              </span>
            </div>
            {/* 一条 flow 一行，两栏排；点名字跳到能处理它的那一步 */}
            <ul style={{ columns: '2 320px', columnGap: 32, margin: 0, padding: 0, listStyle: 'none' }}>
              {data.missing[r]!.map((f) => (
                <li key={f.activity_id} style={{ breakInside: 'avoid', padding: '3px 0' }}>
                  {link(f, fixStep(r))}
                  {f.stage && <span style={{ color: C.muted, fontSize: 13 }}> · {f.stage}</span>}
                </li>
              ))}
            </ul>
          </div>
        ))
      )}
    </div>
  )
}
