import { useEffect, useMemo, useState } from 'react'
import { Alert, Empty, Segmented, Select, Spin, Table, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import {
  ApiError,
  getResults,
  type Datapoint,
  type MissingReason,
  type ResultFlow,
  type Results,
} from './api'
import { formatNumber, MISSING_TEXT, SHORT_NAMES } from './format'
import ExportButtons from './ExportButtons'
import InterpretationPanel, { type FixStep } from './InterpretationPanel'
import SensitivityPanel from './SensitivityPanel'

// ③ 结果页（M4，#11）：选一个影响指标 → 每功能单位的总量、覆盖率、按 阶段 → 过程 → flow 分组的清单。
// 总量下面是 ④ 解读（M6，#19）：热点、贡献最大的 flow、完整性（见 InterpretationPanel）；
// 再下面是敏感性分析（S5）：换成 Agent 的其他建议，总量变多少（见 SensitivityPanel）。
// 算不出的 flow 不当 0：显示原因，并在覆盖率里说明有几条没算进去。

// 指标多于这个数时改用下拉框，避免一排按钮超出页面
const MAX_TABS = 4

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
}

export default function ResultsPage({ datapoint, onOpenFlow }: Props) {
  const [results, setResults] = useState<Results | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [code, setCode] = useState<string | null>(null)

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

  if (!datapoint) {
    return <Empty style={{ marginTop: 48 }} description="Choose a datapoint above to see its results." />
  }
  if (error) return <Alert style={{ marginTop: 24 }} type="info" title={error} showIcon />
  if (!results || !category) return <Spin style={{ display: 'block', marginTop: 48 }} />

  const total = category.per_fu
  const share = (v: number | null) =>
    v === null || total === 0 ? '' : `${Math.round((v / total) * 1000) / 10}%`
  const perFu = `${category.unit} per ${results.functional_unit ?? 'functional unit'}`
  const { coverage } = category
  const notCounted = coverage.flows - coverage.with_value

  const columns: TableColumnsType<Row> = [
    {
      title: 'Stage / process / flow',
      dataIndex: 'name',
      render: (name: string, r) =>
        r.level === 'flow' ? name : <Typography.Text strong={r.level === 'stage'}>{name}</Typography.Text>,
    },
    {
      title: 'Quantity',
      width: 140,
      render: (_, r) => {
        const f = r.flow
        if (!f || f.quantity === null) return null
        return `${formatNumber(f.quantity)} ${f.unit ?? ''}`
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
            <div>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                per {f.factor.unit} · {f.factor.source}
                {converted}
              </Typography.Text>
            </div>
          </div>
        )
      },
    },
    {
      title: `${category.unit} / FU`,
      align: 'right',
      width: 150,
      render: (_, r) => {
        if (r.value !== null) {
          return <Typography.Text strong={r.level !== 'flow'}>{formatNumber(r.value)}</Typography.Text>
        }
        const reason = r.flow?.missing[category.code]
        return (
          <Typography.Text type="warning" style={{ fontSize: 12 }}>
            {reason ? `Not counted: ${MISSING_TEXT[reason]}` : '—'}
          </Typography.Text>
        )
      },
    },
    { title: 'Share', align: 'right', width: 80, render: (_, r) => share(r.value) },
  ]

  return (
    <div style={{ marginTop: 24 }}>
      {/* 一行：左边切换指标，右边导出 */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
        <div>
          {results.categories.length > 1 && results.categories.length <= MAX_TABS && (
            <Segmented
              value={category.code}
              onChange={(v) => setCode(String(v))}
              options={results.categories.map((c) => ({
                value: c.code,
                label: SHORT_NAMES[c.code] ?? c.name,
                title: `${c.method} — ${c.name} (${c.unit})`,
              }))}
            />
          )}
          {results.categories.length > MAX_TABS && (
            <Select
              aria-label="Impact category"
              value={category.code}
              onChange={setCode}
              style={{ width: 360, maxWidth: '100%' }}
              options={results.categories.map((c) => ({
                value: c.code,
                label: `${SHORT_NAMES[c.code] ?? c.name} (${c.unit})`,
              }))}
            />
          )}
        </div>
        <ExportButtons datapointId={results.datapoint_id} />
      </div>

      <div style={{ margin: '24px 0', borderBottom: '1px solid #e5e5e5', paddingBottom: 16 }}>
        <Typography.Text type="secondary">
          {category.method} — {category.name}
        </Typography.Text>
        <div style={{ fontSize: 32, fontWeight: 600, lineHeight: 1.3 }} data-testid="total-per-fu">
          {formatNumber(category.per_fu)}
        </div>
        <Typography.Text>{perFu}</Typography.Text>
        <div style={{ marginTop: 8 }}>
          <Typography.Text type="secondary">
            Total for the reference flow ({formatNumber(results.reference_amount)}{' '}
            {results.reference_unit}): {formatNumber(category.total)} {category.unit} · Coverage:{' '}
            {coverage.with_value} of {coverage.flows} flows ({Math.round(coverage.share * 100)}%)
          </Typography.Text>
        </div>
      </div>

      {notCounted > 0 && (
        <Alert
          style={{ marginBottom: 12 }}
          type="warning"
          showIcon
          title={`${notCounted} of ${coverage.flows} flows are not counted in this total`}
          description={`${missingSummary(coverage.missing)}. The total is incomplete until they are resolved on the Review page.`}
        />
      )}
      {results.warnings.map((w) => (
        <Alert key={w} style={{ marginBottom: 12 }} type="warning" showIcon title={w} />
      ))}

      <InterpretationPanel
        datapointId={results.datapoint_id}
        category={category.code}
        shortName={SHORT_NAMES[category.code] ?? category.name}
        onOpenFlow={onOpenFlow}
      />

      <SensitivityPanel
        datapointId={results.datapoint_id}
        category={category.code}
        shortName={SHORT_NAMES[category.code] ?? category.name}
      />

      <div style={{ margin: '28px 0 8px', paddingTop: 16, borderTop: '1px solid #e5e5e5' }}>
        <Typography.Title level={5} style={{ margin: 0 }}>
          Inventory by stage and process
        </Typography.Title>
      </div>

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
    </div>
  )
}
