import { useEffect, useMemo, useState } from 'react'
import { Alert, Empty, Segmented, Select, Spin, Table, Tooltip, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import {
  ApiError,
  getResults,
  type Datapoint,
  type MissingReason,
  type ResultFlow,
  type Results,
} from './api'
import { formatNumber, impactScale, LONG_NAMES, MISSING_TEXT, perUnit, SHORT_NAMES } from './format'
import ExportButtons from './ExportButtons'
import InterpretationPanel, { type FixStep, type View } from './InterpretationPanel'
import type { Go } from './pages'
import DataQualityPanel from './DataQualityPanel'
import SensitivityPanel from './SensitivityPanel'
import { C, FONT_DISPLAY, NUM } from './theme'
import { ArrowLink, Bar, CalmNote, Card, Mono, PageHeader } from './ui'

// ④ 结果页（M4 #11 + M6 #19 + S5；10/23 照“舒适版”效果图）：
// 上面一张卡片四格——选影响指标 / 每功能单位的总量 / 覆盖率 / 还没算进去的条数；
// 下面 Analysis 卡片分五个视图：Hotspots（阶段 × 类别 + 类别占比）/ Contributors / Completeness /
// Sensitivity（换成 Agent 的其他建议，总量变多少）/ Data quality（S1：DQR 加权分 + 逐条打分，10/26）/
// Raw data（按 阶段 → 过程 → flow 分组的清单）。
// 算不出的 flow 不当 0：显示原因，并在覆盖率里说明有几条没算进去。kg 太大时整页改用 t。

type Tab = View | 'sensitivity' | 'quality' | 'raw'

// 表格的一行：阶段、过程或 flow（阶段和过程用 children 展开成树）
interface Row {
  key: string
  level: 'stage' | 'process' | 'flow'
  name: string
  value: number | null // 每功能单位
  flow?: ResultFlow
  children?: Row[]
}

function missingSummary(missing: Partial<Record<MissingReason, number>>) {
  return Object.entries(missing)
    .map(([reason, n]) => `${n} ${MISSING_TEXT[reason as MissingReason]}`)
    .join(', ')
}

interface Props {
  datapoint: Datapoint | null
  onOpenFlow?: (activityId: number, step: FixStep) => void // 完整性列表里点一条 flow：跳到能处理它的页面
  go?: Go
}

// 上面那张卡片的一格
function Cell({ label, children, last }: { label: string; children: React.ReactNode; last?: boolean }) {
  return (
    <div style={{ padding: '20px 26px', borderRight: last ? undefined : `1px solid ${C.lineSoft}`, minWidth: 0 }}>
      <div style={{ fontSize: 13, fontWeight: 600, color: C.soft, marginBottom: 6 }}>{label}</div>
      {children}
    </div>
  )
}

export default function ResultsPage({ datapoint, onOpenFlow, go }: Props) {
  const [results, setResults] = useState<Results | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [code, setCode] = useState<string | null>(null)
  const [tab, setTab] = useState<Tab>('hotspots')

  useEffect(() => {
    if (!datapoint) return
    getResults(datapoint.id)
      .then((r) => {
        setResults(r)
        setCode(r.categories[0]?.code ?? null)
      })
      .catch((e: unknown) => setError(e instanceof ApiError ? e.message : 'Could not load results.'))
  }, [datapoint])

  const category = results?.categories.find((c) => c.code === code) ?? null

  const rows = useMemo<Row[]>(() => {
    if (!results || !code) return []
    return results.stages.map((s) => ({
      key: `s${s.id ?? 'none'}`,
      level: 'stage',
      name: s.name,
      value: s.totals[code],
      children: s.processes.map((p) => ({
        key: `s${s.id ?? 'none'}-p${p.id ?? 'none'}`,
        level: 'process',
        name: p.name,
        value: p.totals[code],
        children: p.flows.map((f) => ({
          key: `f${f.activity_id}`,
          level: 'flow',
          name: f.name,
          value: f.impacts[code],
          flow: f,
        })),
      })),
    }))
  }, [results, code])

  const header = (actions?: React.ReactNode) => (
    <PageHeader title="Results" subtitle="Impact per functional unit and where it comes from." actions={actions} />
  )
  if (!datapoint) {
    return (
      <>
        {header()}
        <Empty style={{ marginTop: 48 }} description="Choose a datapoint in the side bar to see its results." />
      </>
    )
  }
  if (error)
    return (
      <>
        {header()}
        <Alert type="info" title={error} showIcon />
      </>
    )
  if (!results || !category) return <Spin style={{ display: 'block', marginTop: 48 }} />

  const scale = impactScale(category.unit, category.per_fu)
  const k = scale.factor
  const total = category.per_fu
  const share = (v: number | null) =>
    v === null || total === 0 ? '' : `${Math.round((v / total) * 1000) / 10}%`
  const fu = perUnit(results.functional_unit)
  const { coverage } = category
  const notCounted = coverage.flows - coverage.with_value
  const shortName = SHORT_NAMES[category.code] ?? category.name

  const columns: TableColumnsType<Row> = [
    {
      title: 'Stage / process / flow',
      dataIndex: 'name',
      render: (name: string, r) =>
        r.level === 'flow' ? name : <Typography.Text strong={r.level === 'stage'}>{name}</Typography.Text>,
    },
    {
      title: 'Quantity',
      width: 150,
      render: (_, r) => {
        const f = r.flow
        if (!f || f.quantity === null) return null
        return <Mono>{`${formatNumber(f.quantity)} ${f.unit ?? ''}`}</Mono>
      },
    },
    {
      title: 'Factor',
      render: (_, r) => {
        const f = r.flow
        if (!f?.factor) return null
        const converted =
          f.conversion_factor !== null && f.conversion_factor !== 1 && f.converted_quantity !== null
            ? ` · ${formatNumber(f.converted_quantity)} ${f.factor.unit} after conversion`
            : ''
        return (
          <div>
            <Typography.Text ellipsis={{ tooltip: f.factor.name }}>{f.factor.name}</Typography.Text>
            <div style={{ color: C.muted, fontSize: 12.5 }}>
              per {f.factor.unit} · {f.factor.source}
              {converted}
            </div>
          </div>
        )
      },
    },
    {
      title: `${scale.unit} / FU`,
      align: 'right',
      width: 150,
      render: (_, r) => {
        if (r.value !== null) {
          return <Mono style={{ fontWeight: r.level !== 'flow' ? 600 : 400 }}>{formatNumber(r.value * k)}</Mono>
        }
        const reason = r.flow?.missing[category.code]
        return (
          <span style={{ color: C.amber, fontSize: 12.5 }}>{reason ? `Not counted: ${MISSING_TEXT[reason]}` : '—'}</span>
        )
      },
    },
    { title: 'Share', align: 'right', width: 80, render: (_, r) => <Mono muted>{share(r.value)}</Mono> },
  ]

  const panel = (view: View) => (
    <InterpretationPanel
      datapointId={results.datapoint_id}
      category={category.code}
      shortName={shortName}
      onOpenFlow={onOpenFlow}
      show={view}
      scale={scale}
    />
  )

  return (
    <div>
      {header(<ExportButtons datapointId={results.datapoint_id} />)}

      {/* 四格：指标 / 每功能单位 / 覆盖率 / 还没算进去的 */}
      <Card padding={0} style={{ marginBottom: 18 }}>
        <div style={{ display: 'grid', gridTemplateColumns: 'minmax(300px, 1.05fr) minmax(0, 1.25fr) minmax(0, 0.9fr) minmax(0, 0.9fr)', alignItems: 'stretch' }}>
          <Cell label="Impact category">
            <Select
              aria-label="Impact category"
              value={category.code}
              onChange={(v) => setCode(String(v))}
              style={{ width: '100%' }}
              options={results.categories.map((c) => ({
                value: c.code,
                label: `${SHORT_NAMES[c.code] ?? c.name}${LONG_NAMES[c.code] ? ` · ${LONG_NAMES[c.code]}` : ''}`,
                title: `${c.method} — ${c.name} (${c.unit})`,
              }))}
            />
          </Cell>
          <Cell label="Per functional unit">
            <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, flexWrap: 'wrap' }}>
              <span
                data-testid="total-per-fu"
                style={{ fontFamily: FONT_DISPLAY, fontSize: 40, fontWeight: 600, letterSpacing: -0.6, lineHeight: 1.1, color: C.ink, ...NUM }}
              >
                {/* 一条都没算进去时不显示 0（不是“排放为 0”，而是还没有结果） */}
                {coverage.with_value === 0 ? '—' : formatNumber(category.per_fu * k)}
              </span>
              <span style={{ color: C.soft }}>{coverage.with_value === 0 ? 'No flows counted yet' : `${scale.unit} / ${fu}`}</span>
            </div>
          </Cell>
          <Cell label="Coverage">
            <div style={{ display: 'flex', alignItems: 'baseline', gap: 6 }}>
              <span style={{ fontFamily: FONT_DISPLAY, fontSize: 28, fontWeight: 600, ...NUM }}>{coverage.with_value}</span>
              <span style={{ color: C.muted }}>of {coverage.flows} flows</span>
            </div>
            <div style={{ marginTop: 8 }}>
              <Bar share={coverage.share} height={8} color={C.leaf} />
            </div>
          </Cell>
          <Cell label="Not counted yet" last>
            {notCounted > 0 ? (
              <>
                <Tooltip title={missingSummary(coverage.missing)}>
                  <div style={{ display: 'flex', alignItems: 'baseline', gap: 6 }}>
                    <span style={{ fontFamily: FONT_DISPLAY, fontSize: 28, fontWeight: 600, ...NUM }}>{notCounted}</span>
                    <span>flows</span>
                  </div>
                </Tooltip>
                <ArrowLink onClick={() => (go ? go('review') : setTab('completeness'))}>Resolve in Review</ArrowLink>
              </>
            ) : (
              <div style={{ color: C.leaf, fontWeight: 500, marginTop: 8 }}>Every flow is counted</div>
            )}
          </Cell>
        </div>
      </Card>

      {results.warnings.map((w) => (
        <CalmNote key={w} style={{ marginBottom: 14 }}>
          {w}
        </CalmNote>
      ))}

      <Card
        title="Analysis"
        extra={
          <Segmented<Tab>
            value={tab}
            onChange={setTab}
            options={[
              { value: 'hotspots', label: 'Hotspots' },
              { value: 'contributors', label: 'Contributors' },
              {
                value: 'completeness',
                label: notCounted > 0 ? `Completeness ${notCounted}` : 'Completeness',
              },
              { value: 'sensitivity', label: 'Sensitivity' },
              { value: 'quality', label: 'Data quality' },
              { value: 'raw', label: 'Raw data' },
            ]}
          />
        }
        padding="18px 24px 24px"
      >
        {tab === 'hotspots' && panel('hotspots')}
        {tab === 'contributors' && panel('contributors')}
        {tab === 'completeness' && panel('completeness')}
        {tab === 'sensitivity' && (
          <SensitivityPanel datapointId={results.datapoint_id} category={category.code} shortName={shortName} />
        )}
        {tab === 'quality' && (
          <DataQualityPanel datapointId={results.datapoint_id} category={category.code} shortName={shortName} />
        )}
        {tab === 'raw' && (
          <Table<Row>
            size="small"
            rowKey="key"
            columns={columns}
            dataSource={rows}
            pagination={false}
            // 默认全部展开（阶段和过程）；研究员可以收起不看的
            expandable={{
              defaultExpandedRowKeys: rows.flatMap((r) => [r.key, ...(r.children ?? []).map((c) => c.key)]),
            }}
          />
        )}
      </Card>
    </div>
  )
}
