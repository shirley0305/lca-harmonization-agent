import { useEffect, useMemo, useState } from 'react'
import { Alert, Table, Tooltip, Typography } from 'antd'
import {
  ApiError,
  getDataQuality,
  getSensitivity,
  type ActivityQuality,
  type DataQuality,
  type DqrDimension,
  type FlowSensitivity,
  type Sensitivity,
  type Uncertainty,
} from './api'
import { QualityDrawer, ScoreCell } from './DataQualityPanel'
import { DQR_NAMES, DQR_SHORT, formatNumber, formatRange, signedPct } from './format'
import { SensitivityDrawer } from './SensitivityPanel'
import { C, FONT_DISPLAY, NUM } from './theme'
import { ArrowLink, Bar, CalmNote, Mono } from './ui'

// 结果页的 Reliability 标签（11/3，用户要求合并标签）：回答“这个数有多可信？”
// 原来的 Data quality（S1）、Sensitivity（S5）两个标签和新的不确定性分析（FR-34）合在一起：
// - 上面三格：95% 范围（可展开分布图）、加权 DQR 分、换因子后总量的最大变化
// - 一句结论：范围主要被哪条 flow 撑宽、为什么
// - 一张表，每行一条算进结果的 flow：占比、5 个 DQR 分、对范围宽度的贡献、换因子的变化；
//   点名字改 DQR 分（保存后整页重算），点变化看每个候选因子

const FIRST_ROWS = 10
// 三格一排，中间细竖线；窄的时候竖着排、用横线分开（11/3 用户：再整洁一点）
const SUMMARY_CSS = `
.rel-row { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); margin: 4px 0 22px; }
.rel-row .rel-cell { border-left: 1px solid ${C.lineSoft}; padding: 2px 24px; }
.rel-row .rel-cell:first-child { border-left: 0; padding-left: 0; }
@media (max-width: 900px) {
  .rel-row { grid-template-columns: 1fr; gap: 14px; }
  .rel-row .rel-cell { border-left: 0; padding-left: 0; }
}
`
const pct = (x: number) => {
  const v = Math.abs(x) * 100
  return `${v >= 10 ? v.toFixed(0) : v >= 1 ? v.toFixed(1) : v >= 0.01 ? v.toFixed(2) : '<0.01'}%`
}

interface Props {
  datapointId: number
  category: string
  shortName: string
  scale: { factor: number; unit: string }
  uncertainty: Uncertainty | null // 结果页读一次，顶部卡片和这里共用
  uncertaintyError: string | null
  onSaved: () => void // 改了 DQR 分：结果页重新读不确定性
}

interface Row {
  flow: ActivityQuality
  spread: number | null
  change: number | null // 换成 Agent 其他建议后总量的最大变化
}

// 某条 flow 换成其他建议后，总量变化最大的那个（和原来 Sensitivity 标签同一个算法）
function biggestChange(f: FlowSensitivity, category: string): number | null {
  let best: number | null = null
  for (const o of f.options) {
    const c = o.current ? null : o.results[category]?.change
    if (c === null || c === undefined) continue
    if (best === null || Math.abs(c) > Math.abs(best)) best = c
  }
  return best
}

function Summary({ label, value, detail }: { label: string; value: React.ReactNode; detail: React.ReactNode }) {
  return (
    <div className="rel-cell" style={{ minWidth: 0 }}>
      <div style={{ fontSize: 13, color: C.muted }}>{label}</div>
      <div style={{ fontFamily: FONT_DISPLAY, fontSize: 22, fontWeight: 600, margin: '2px 0 3px', whiteSpace: 'nowrap', ...NUM }}>
        {value}
      </div>
      <div title={typeof detail === 'string' ? detail : undefined} style={{ fontSize: 12.5, color: C.muted, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{detail}</div>
    </div>
  )
}

// 1 万轮模拟的分布：中间 95% 绿色，竖线 = 算出来的结果
function Distribution({ u, k, unit }: { u: Uncertainty; k: number; unit: string }) {
  const bins = u.histogram
  if (bins.length === 0) return null
  const W = 600
  const H = 150
  const lo = bins[0].low
  const hi = bins[bins.length - 1].high
  const x = (v: number) => ((v - lo) / (hi - lo || 1)) * W
  const max = Math.max(...bins.map((b) => b.runs), 1)
  const bw = W / bins.length
  return (
    <figure aria-label="Distribution of simulated totals" style={{ margin: '4px 0 20px', maxWidth: 640 }}>
      <div style={{ fontSize: 13, color: C.muted, marginBottom: 10 }}>
        Possible totals from {u.runs.toLocaleString('en')} simulated runs ({unit} per functional unit)
      </div>
      <svg viewBox={`0 -6 ${W} ${H + 30}`} width="100%" role="img" aria-hidden style={{ overflow: 'visible' }}>
        {bins.map((b, i) => {
          const mid = (b.low + b.high) / 2
          const h = (b.runs / max) * (H - 8)
          return (
            <rect
              key={i}
              x={i * bw + 1}
              y={H - h}
              width={bw - 2}
              height={h}
              rx={2}
              fill={mid >= u.low && mid <= u.high ? C.leafSoft : C.lineSoft}
            />
          )
        })}
        {[u.low, u.high].map((v) => (
          <line key={v} x1={x(v)} x2={x(v)} y1={0} y2={H} stroke={C.faint} strokeDasharray="3 3" />
        ))}
        <line x1={x(u.total)} x2={x(u.total)} y1={-6} y2={H} stroke={C.pine} strokeWidth={2} />
        {[
          [u.low, false],
          [u.total, true],
          [u.high, false],
        ].map(([v, main]) => (
          <text
            key={String(v)}
            x={x(v as number)}
            y={H + 20}
            textAnchor="middle"
            fontSize={12.5}
            fill={main ? C.pine : C.muted}
            fontWeight={main ? 600 : 400}
          >
            {formatNumber((v as number) * k)}
          </text>
        ))}
      </svg>
      <figcaption style={{ fontSize: 12.5, color: C.muted, marginTop: 4 }}>
        Green: the middle 95% of runs · dark line: the calculated result
      </figcaption>
    </figure>
  )
}

export default function ReliabilityPanel({
  datapointId,
  category,
  shortName,
  scale,
  uncertainty,
  uncertaintyError,
  onSaved,
}: Props) {
  const [quality, setQuality] = useState<DataQuality | null>(null)
  const [sensitivity, setSensitivity] = useState<Sensitivity | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [version, setVersion] = useState(0) // 改了分 → 重新读取
  const [showAll, setShowAll] = useState(false)
  const [showDistribution, setShowDistribution] = useState(false)
  const [editing, setEditing] = useState<number | null>(null)
  const [factors, setFactors] = useState<number | null>(null)

  useEffect(() => {
    let active = true
    getDataQuality(datapointId, category)
      .then((d) => active && setQuality(d))
      .catch((e: unknown) => active && setError(e instanceof ApiError ? e.message : 'Could not load the data quality.'))
    return () => {
      active = false
    }
  }, [datapointId, category, version])

  useEffect(() => {
    let active = true
    // 敏感性只影响 “Other factor” 一列：读不到时那一列空着，不挡整页
    getSensitivity(datapointId, category, 100)
      .then((d) => active && setSensitivity(d))
      .catch(() => active && setSensitivity(null))
    return () => {
      active = false
    }
  }, [datapointId, category])

  const rows: Row[] = useMemo(() => {
    if (!quality) return []
    const spread = new Map((uncertainty?.category === category ? uncertainty.flows : []).map((f) => [f.activity_id, f.spread_share]))
    const changes = new Map(
      (sensitivity?.category === category ? sensitivity.flows : []).map((f) => [f.activity_id, biggestChange(f, category)]),
    )
    return quality.activities
      .filter((a) => a.share !== null)
      .map((a) => ({ flow: a, spread: spread.get(a.activity_id) ?? null, change: changes.get(a.activity_id) ?? null }))
      .sort((a, b) => (b.spread ?? 0) - (a.spread ?? 0) || Math.abs(b.flow.share ?? 0) - Math.abs(a.flow.share ?? 0))
  }, [quality, uncertainty, sensitivity, category])

  if (error) return <Alert type="error" showIcon title={error} style={{ marginBottom: 16 }} />
  if (!quality) return null
  if (!quality.summary) return <Typography.Paragraph type="secondary">{quality.note}</Typography.Paragraph>
  if (rows.length === 0) {
    return <p style={{ color: C.muted, margin: 0 }}>Nothing is counted yet: accept factors on the Match & review page first.</p>
  }

  const dims = quality.dimensions
  const k = scale.factor
  const u = uncertainty?.category === category ? uncertainty : null

  // 整份研究的 DQR：5 个维度加权分的平均（每个维度的分在悬停提示里）
  const dimScores = dims.map((d) => quality.summary!.dimensions[d]?.score ?? null)
  const known = dimScores.filter((s): s is number => s !== null)
  const overall = known.length ? known.reduce((a, b) => a + b, 0) / known.length : null
  const rated = Math.max(...dims.map((d) => quality.summary!.dimensions[d]?.flows ?? 0))

  // 换因子：变化最大的那条 flow（绝对值）
  const swing = rows.reduce<Row | null>(
    (best, r) => (r.change !== null && (best === null || Math.abs(r.change) > Math.abs(best.change!)) ? r : best),
    null,
  )

  // 结论：范围主要被谁撑宽、它最差的是哪个维度
  const top = rows[0]
  const worst = (a: ActivityQuality): DqrDimension | null =>
    dims.reduce<DqrDimension | null>((w, d) => ((a.ratings[d].score ?? 0) > (w ? (a.ratings[w].score ?? 0) : 0) ? d : w), null)
  const topWorst = worst(top.flow)
  const reason = topWorst ? `its weakest score is ${DQR_NAMES[topWorst].toLowerCase()} ${top.flow.ratings[topWorst].score}` : ''

  const shown = showAll ? rows : rows.slice(0, FIRST_ROWS)
  const editingFlow = rows.find((r) => r.flow.activity_id === editing)?.flow ?? null

  return (
    <div>
      <style>{SUMMARY_CSS}</style>
      <div className="rel-row">
        <Summary
          label="95% range"
          value={
            u ? (
              <span data-testid="uncertainty-range">
                {formatRange(u.low * k, u.high * k)} <span style={{ fontSize: 14, fontWeight: 400, color: C.soft }}>{scale.unit}</span>
              </span>
            ) : (
              '—'
            )
          }
          detail={
            u ? (
              <>
                {u.total ? `−${pct(1 - u.low / u.total)} / +${pct(u.high / u.total - 1)} · ` : ''}
                <Typography.Link onClick={() => setShowDistribution((s) => !s)}>
                  {showDistribution ? 'Hide distribution' : 'Show distribution'}
                </Typography.Link>
              </>
            ) : (
              (uncertaintyError ?? 'Calculating…')
            )
          }
        />
        <Summary
          label="Data quality (1 best – 5 worst)"
          value={
            <Tooltip
              title={dims.map((d, i) => (
                <div key={d}>
                  {DQR_NAMES[d]}: {dimScores[i] === null ? '—' : dimScores[i]!.toFixed(1)}
                </div>
              ))}
            >
              <span>{overall === null ? '—' : overall.toFixed(1)}</span>
            </Tooltip>
          }
          detail={`Weighted by share of ${shortName} · ${rated} of ${rows.length} rated`}
        />
        <Summary
          label="If another factor is used"
          value={swing ? signedPct(swing.change!) : '—'}
          detail={
            swing ? `Largest change, from ${swing.flow.name}` : 'No other suggested factors yet'
          }
        />
      </div>

      {u && showDistribution && <Distribution u={u} k={k} unit={scale.unit} />}

      {u && top.spread !== null && (
        <CalmNote style={{ marginBottom: 18 }}>
          <span style={{ color: C.ink }}>
            {top.spread >= 0.5 ? (
              <>
                <b>{top.flow.name}</b> causes most of the range width ({pct(top.spread)}): it is {pct(top.flow.share ?? 0)} of the
                result{reason ? ` and ${reason}` : ''}. Better data for this flow would narrow the range the most.
              </>
            ) : (
              <>
                The spread comes from several flows. The largest part ({pct(top.spread)}) is <b>{top.flow.name}</b>
                {reason ? `, where ${reason}` : ''}.
              </>
            )}
          </span>
        </CalmNote>
      )}

      <Table<Row>
        size="small"
        rowKey={(r) => r.flow.activity_id}
        pagination={false}
        dataSource={shown}
        tableLayout="fixed"
        scroll={{ x: 960 }}
        columns={[
          {
            title: 'Flow',
            render: (_, r) => (
              <div style={{ minWidth: 0 }}>
                {/* 12/16：名字被截断时提示里也有全名 */}
                <Tooltip
                  title={
                    <>
                      {r.flow.name}
                      <br />
                      Click to change the data quality scores
                    </>
                  }
                  mouseEnterDelay={0.3}
                >
                  <Typography.Link onClick={() => setEditing(r.flow.activity_id)} ellipsis>
                    {r.flow.name}
                  </Typography.Link>
                </Tooltip>
                <Typography.Text type="secondary" ellipsis={{ tooltip: r.flow.stage }} style={{ display: 'block', fontSize: 12.5 }}>
                  {r.flow.stage}
                </Typography.Text>
              </div>
            ),
          },
          {
            title: 'Share',
            align: 'right',
            width: 80,
            render: (_, r) => <Mono>{pct(r.flow.share ?? 0)}</Mono>,
          },
          {
            // 表头两行：Data quality + 和下面分数对齐的 5 个维度简写（悬停看全名）
            title: (
              <div>
                <div>Data quality</div>
                <div style={{ display: 'grid', gridTemplateColumns: `repeat(${dims.length}, 1fr)`, maxWidth: 220, marginTop: 2 }}>
                  {dims.map((d) => (
                    <Tooltip key={d} title={DQR_NAMES[d]}>
                      <span style={{ textAlign: 'center', fontSize: 11.5, fontWeight: 400, color: C.muted }}>{DQR_SHORT[d]}</span>
                    </Tooltip>
                  ))}
                </div>
              </div>
            ),
            width: 250,
            render: (_, r) => (
              <div style={{ display: 'grid', gridTemplateColumns: `repeat(${dims.length}, 1fr)`, maxWidth: 220 }}>
                {dims.map((d) => (
                  <span key={d} style={{ textAlign: 'center' }}>
                    <ScoreCell r={r.flow.ratings[d]} />
                  </span>
                ))}
              </div>
            ),
          },
          {
            // 12/15 用户：“spread”看不懂 → 说清楚是 95% 范围的宽度，悬停解释
            title: (
              <Tooltip title="How much of the width of the 95% range comes from this flow's uncertainty. Better data for the top flows narrows the range the most.">
                <span style={{ borderBottom: `1px dotted ${C.faint}`, cursor: 'help' }}>Share of the range width</span>
              </Tooltip>
            ),
            width: 190,
            render: (_, r) =>
              r.spread === null ? (
                <span style={{ color: C.faint }}>—</span>
              ) : (
                <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) 54px', gap: 10, alignItems: 'center' }}>
                  <Bar share={r.spread} height={8} />
                  <Mono muted style={{ textAlign: 'right' }}>
                    {pct(r.spread)}
                  </Mono>
                </div>
              ),
          },
          {
            title: (
              <Tooltip title="How much the total would change if this flow used the agent's other suggested factor">
                <span>Other factor</span>
              </Tooltip>
            ),
            align: 'right',
            width: 110,
            render: (_, r) =>
              r.change === null ? (
                <span style={{ color: C.faint }}>—</span>
              ) : (
                <Tooltip title="See each suggested factor" mouseEnterDelay={0.3}>
                  <a onClick={() => setFactors(r.flow.activity_id)} style={{ color: Math.abs(r.change) >= 0.05 ? C.amber : C.soft }}>
                    <Mono style={{ color: 'inherit' }}>{signedPct(r.change)}</Mono>
                  </a>
                </Tooltip>
              ),
          },
        ]}
      />
      {!showAll && rows.length > FIRST_ROWS && (
        <div style={{ marginTop: 14 }}>
          <ArrowLink onClick={() => setShowAll(true)}>Show all {rows.length} counted flows</ArrowLink>
        </div>
      )}

      <Typography.Paragraph type="secondary" style={{ fontSize: 12.5, marginTop: 16, marginBottom: 0, maxWidth: 900 }}>
        How the range is worked out: each flow varies around its calculated value, more widely when its data quality scores
        are poor (the ecoinvent pedigree method); {u ? u.runs.toLocaleString('en') : '10,000'} random runs give the
        range. Not included: the factors&apos; own uncertainty, which the factor library does not hold.
        {u && u.flows_defaulted > 0
          ? ` ${u.flows_defaulted} flow${u.flows_defaulted === 1 ? '' : 's'} without a score use ${u.default_score} for the missing scores.`
          : ''}
      </Typography.Paragraph>

      {editingFlow && (
        <QualityDrawer
          key={editingFlow.activity_id}
          flow={editingFlow}
          dims={dims}
          shortName={shortName}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null)
            setVersion((v) => v + 1)
            onSaved()
          }}
        />
      )}
      <SensitivityDrawer datapointId={datapointId} activityId={factors} onClose={() => setFactors(null)} />
    </div>
  )
}
