import { useEffect, useState } from 'react'
import { Alert, Segmented, Table, Tooltip, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { ApiError, getInterpretation, type FlowRef, type Hotspot, type Interpretation, type MissingReason } from './api'
import { categoryLabel, formatImpact, MISSING_TEXT, SHORT_NAMES } from './format'
import { C, SHADES } from './theme'
import { Bar, Mono, SectionLabel } from './ui'

// ④ Interpretation（M6，#19；10/23 照“舒适版”效果图）。结果页 Analysis 卡片里的视图
// （11/3 起 breakdown = hotspots + contributors 一起显示；completeness 放在 Raw data 的 “Not counted” 里）：
// hotspots —— 左边 阶段 × 类别（同专家 Hotspot sheet，底色深浅 = 占比），右边各类别占比条；
// contributors —— 贡献最大的 flow；completeness —— 算不出的 flow（点名字跳过去处理）。
// scale：整页统一的单位倍数（kg 太大时显示 t），由结果页给。

// 热点表的行按什么分组（11/3：原来叫 Tier 1 / Tier 2，用户看不懂 → 改成说清楚的名字，并加 GHG scope，FR-35）
type Tier = 'tier1' | 'tier2' | 'ghg'
// 12/21 用户：按钮有大有小不好看 → 短名字 + 一样宽，悬停写全意思（表头仍写 “category and use”）
const GROUP_BY: { value: Tier; label: string; rows: string; hint: string }[] = [
  { value: 'tier1', label: 'Category', rows: 'category', hint: 'One row per hotspot category, as in the expert’s Hotspot sheet' },
  { value: 'tier2', label: 'Use', rows: 'category and use', hint: 'Category split by use, e.g. Electricity · Office' },
  { value: 'ghg', label: 'Scope', rows: 'GHG scope', hint: 'GHG scope: Scope 1 direct, Scope 2 purchased electricity, Scope 3 value chain' },
]

// GHG scope 视图上面一排三个数：Scope 1 / 2 / 3 各占多少（行名以 “Scope N” 开头）
function ScopeTotals({ rows, total, k, unit }: { rows: HotspotRow[]; total: number; k: number; unit: string }) {
  const sums = [1, 2, 3].map((n) => rows.filter((r) => r.category.startsWith(`Scope ${n} `)).reduce((a, r) => a + r.total, 0))
  const names = ['Scope 1 · direct (own fuel, refrigerant)', 'Scope 2 · purchased electricity', 'Scope 3 · value chain']
  return (
    <div role="group" aria-label="Totals by GHG scope" style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', margin: '14px 0 18px' }}>
      {sums.map((v, i) => (
        <div key={i} style={{ padding: '2px 22px', paddingLeft: i === 0 ? 0 : 22, borderLeft: i === 0 ? 0 : `1px solid ${C.lineSoft}`, minWidth: 0 }}>
          <div title={names[i]} style={{ fontSize: 13, color: C.muted, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{names[i]}</div>
          <div style={{ fontSize: 22, fontWeight: 600, margin: '2px 0' }}>{total ? pct(v / total) : '—'}</div>
          <div style={{ fontSize: 12.5, color: C.muted }}>
            {formatImpact(v * k)} {unit}
          </div>
        </div>
      ))}
    </div>
  )
}
export type View = 'breakdown' | 'hotspots' | 'contributors' | 'completeness'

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
// 12/16 修：匹配也在 Match & review 页做了，没匹配的也去那里
const fixStep = (_r: MissingReason): FixStep => 'review'

// 阶段简写：“Organization Level (Overhead)” → “Organization”、“Contract Level” → “Contract”（完整名字在悬停提示里）
const stageShort = (stage: string) => stage.split(/\s+Level\b/)[0] || stage

const pct = (x: number) => `${Math.round(x * 1000) / 10}%`
const pct0 = (x: number) => `${Math.round(x * 100)}%`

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

function HotspotTable({
  rows,
  stages,
  total,
  k,
  firstWidth = 190,
}: {
  rows: HotspotRow[]
  stages: string[]
  total: number
  k: number
  firstWidth?: number // GHG scope 的行名长（Scope 3 · 4 Upstream transportation…），第一列宽一些
}) {
  // 格子底色深浅 = 占总量的比例（最深也只是浅绿，字一直是深色）
  const shade = (v: number | undefined) =>
    v && total ? { background: `rgba(31, 107, 78, ${Math.min(0.04 + (v / total) * 0.26, 0.28).toFixed(3)})` } : undefined
  const columns: TableColumnsType<HotspotRow> = [
    { title: firstWidth > 190 ? 'GHG scope' : 'Category', dataIndex: 'category', fixed: 'left', width: firstWidth, render: (c: string) => <span style={{ fontWeight: 500 }}>{categoryLabel(c)}</span> },
    ...stages.map((s) => ({
      key: s,
      align: 'right' as const,
      width: 140,
      // 阶段名完整显示（可以折成两行），不再截成 “Pre-engage…”
      title: <span style={{ whiteSpace: 'normal', display: 'block', wordBreak: 'normal', overflowWrap: 'normal' }}>{s.replace(/-/g, '\u2011')}</span>, // 连字符处不断行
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
      scroll={{ x: firstWidth + 140 * stages.length + 120 }}
    />
  )
}

export default function InterpretationPanel({
  datapointId,
  category,
  shortName,
  onOpenFlow,
  show = 'breakdown',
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
  // 10/30：鼠标放到名字上时提示点了会去哪一页（名字被省略时提示里也写全名）
  const link = (f: FlowRef, step: FixStep, showName = false) =>
    onOpenFlow ? (
      <Tooltip
        mouseEnterDelay={0.3}
        title={
          <div>
            {showName && <div>{f.name}</div>}
            <div style={{ opacity: showName ? 0.75 : 1 }}>Open in {step === 'upload' ? 'Inventory' : 'Match & review'} →</div>
          </div>
        }
      >
        <Typography.Link onClick={() => onOpenFlow(f.activity_id, step)}>{f.name}</Typography.Link>
      </Tooltip>
    ) : (
      f.name
    )

  const hotspots = () => {
    const { rows, stages } = hotspotRows(data[tier])
    if (rows.length === 0) {
      return <p style={{ color: C.muted, margin: 0 }}>Nothing is counted yet: accept factors on the Match & review page first.</p>
    }
    return (
      // 10/26 修：热点表单独占整行（以前在左边 60% 宽，后面的阶段列和 Total 被裁掉），各类别占比放在表下面
      <div style={{ display: 'grid', gap: 28 }}>
        <div style={{ minWidth: 0 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, marginBottom: 10 }}>
            {/* 11/3 用户选 D：分组按钮放在表的左上方（小号），右边写指标和单位；
                和卡片右上角的 Breakdown / Reliability / Raw data 错开，不再叠在一起 */}
            <Segmented<Tier>
              size="small"
              value={tier}
              onChange={setTier}
              aria-label="Group by"
              options={GROUP_BY.map((g) => ({
                value: g.value,
                label: (
                  <Tooltip title={g.hint}>
                    <span style={{ display: 'inline-block', minWidth: 52, textAlign: 'center' }}>{g.label}</span>
                  </Tooltip>
                ),
              }))}
            />
            <span style={{ fontSize: 13, color: C.muted, whiteSpace: 'nowrap' }}>
              {shortName} · {unit} / FU
            </span>
          </div>
          {tier === 'ghg' && <ScopeTotals rows={rows} total={data.total} k={k} unit={unit} />}
          <HotspotTable rows={rows} stages={stages} total={data.total} k={k} firstWidth={tier === 'ghg' ? 300 : 190} />
        </div>
        {/* 11/3：Breakdown 标签里不再单独画 “Share by category”（热点表的 Total 列已有各类别占比）；单独的 hotspots 视图仍显示 */}
        {show !== 'breakdown' && (
        <div style={{ minWidth: 0, maxWidth: 640 }}>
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
        )}
      </div>
    )
  }

  const contributors = () => {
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

  // 11/3：Breakdown 标签 = 热点 + 最大贡献（原来两个标签），回答“排放主要来自哪里？”
  if (show === 'breakdown') {
    return (
      <div style={{ display: 'grid', gap: 32 }}>
        {hotspots()}
        {data.top_contributors.length > 0 && contributors()}
      </div>
    )
  }
  if (show === 'hotspots') return hotspots()
  if (show === 'contributors') return contributors()

  // completeness
  const missingTotal = REASONS.reduce((n, r) => n + (data.missing[r]?.length ?? 0), 0)
  return (
    <div>
      <SectionLabel>Coverage by impact category</SectionLabel>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))', gap: '10px 32px', marginBottom: 22 }}>
        {data.coverage.map((c) => (
          <div key={c.code}>
            <div style={{ color: C.soft, fontSize: 14, marginBottom: 6 }}>
              {/* 10/30：短名字（GWP100 · 8 of 26 flows），原来 “climate change: GWP100: …” 两个冒号很绕 */}
              {SHORT_NAMES[c.code] ?? c.name} · {c.coverage.with_value} of {c.coverage.flows} flows ({Math.round(c.coverage.share * 100)}%)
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
                    : 'fix in Match & review'}
              </span>
            </div>
            {/* 10/30 整理：单栏，一条 flow 一行（名字太长显示省略号），右边一列对齐的阶段简写；点名字跳到能处理它的那一步 */}
            {/* 两栏排满整行；每栏里一条 flow 一行，名字后面紧跟一列对齐的阶段简写，不留大块空白（10/30） */}
            <ul style={{ margin: 0, padding: 0, listStyle: 'none', columns: '2 420px', columnGap: 48 }}>
              {data.missing[r]!.map((f) => (
                <li
                  key={f.activity_id}
                  style={{ display: 'flex', alignItems: 'baseline', gap: 16, padding: '5px 0', borderBottom: `1px solid ${C.lineSoft}`, breakInside: 'avoid' }}
                >
                  <span title={f.name} style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {link(f, fixStep(r), true)}
                  </span>
                  {f.stage && (
                    <Tooltip title={f.stage}>
                      <span style={{ flex: 'none', width: 110, color: C.muted, fontSize: 13 }}>{stageShort(f.stage)}</span>
                    </Tooltip>
                  )}
                </li>
              ))}
            </ul>
          </div>
        ))
      )}
    </div>
  )
}
