import { useEffect, useState } from 'react'
import { Alert, Segmented, Table, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { ApiError, getInterpretation, type FlowRef, type Hotspot, type Interpretation, type MissingReason } from './api'
import { formatNumber, MISSING_TEXT } from './format'

// ④ Interpretation（M6，#19），显示在结果页的总量下面：
// 热点（行 = 类别，列 = 阶段，同专家 Hotspot sheet）、贡献最大的 flow、完整性（算不出的 flow，点名字跳过去处理）。

type Tier = 'tier1' | 'tier2'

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

interface Props {
  datapointId: number
  category: string
  shortName: string // 如 GWP100
  onOpenFlow?: (activityId: number, step: FixStep) => void
}

interface HotspotRow {
  key: string
  category: string
  values: Record<string, number>
  total: number
}

function HotspotTable({ hotspot, total, unit }: { hotspot: Hotspot; total: number; unit: string }) {
  const rows: HotspotRow[] = hotspot.categories.map((c) => {
    const values: Record<string, number> = {}
    for (const cell of hotspot.cells) if (cell.category === c) values[cell.stage] = cell.value
    return { key: c, category: c, values, total: Object.values(values).reduce((a, b) => a + b, 0) }
  })
  const stages = hotspot.stages.filter((s) => rows.some((r) => r.values[s] !== undefined))
  // 格子底色深浅 = 占总量的比例（越深越是热点）
  const shade = (v: number | undefined) =>
    v && total ? { background: `rgba(58, 125, 92, ${Math.min(0.08 + (v / total) * 0.6, 0.68)})` } : undefined
  const columns: TableColumnsType<HotspotRow> = [
    { title: 'Category', dataIndex: 'category', fixed: 'left', width: 220 },
    ...stages.map((s) => ({
      title: s,
      key: s,
      align: 'right' as const,
      width: 130,
      onCell: (r: HotspotRow) => ({ style: shade(r.values[s]) }),
      render: (_: unknown, r: HotspotRow) => (r.values[s] === undefined ? '' : formatNumber(r.values[s])),
    })),
    {
      title: 'Total',
      key: 'total',
      align: 'right',
      width: 140,
      render: (_, r) => (
        <span>
          <Typography.Text strong>{formatNumber(r.total)}</Typography.Text>{' '}
          <Typography.Text type="secondary">{total ? pct(r.total / total) : ''}</Typography.Text>
        </span>
      ),
    },
  ]
  return (
    <Table<HotspotRow>
      size="small"
      rowKey="key"
      columns={columns}
      dataSource={rows}
      pagination={false}
      scroll={{ x: 220 + 130 * stages.length + 140 }}
      summary={() => (
        <Table.Summary.Row>
          <Table.Summary.Cell index={0}>
            <Typography.Text strong>Total ({unit} / FU)</Typography.Text>
          </Table.Summary.Cell>
          {stages.map((s, i) => (
            <Table.Summary.Cell key={s} index={i + 1} align="right">
              {formatNumber(rows.reduce((a, r) => a + (r.values[s] ?? 0), 0))}
            </Table.Summary.Cell>
          ))}
          <Table.Summary.Cell index={stages.length + 1} align="right">
            <Typography.Text strong>{formatNumber(total)}</Typography.Text>
          </Table.Summary.Cell>
        </Table.Summary.Row>
      )}
    />
  )
}

export default function InterpretationPanel({ datapointId, category, shortName, onOpenFlow }: Props) {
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

  const link = (f: FlowRef, step: FixStep) =>
    onOpenFlow ? (
      <Typography.Link onClick={() => onOpenFlow(f.activity_id, step)}>{f.name}</Typography.Link>
    ) : (
      f.name
    )
  const missingTotal = REASONS.reduce((n, r) => n + (data.missing[r]?.length ?? 0), 0)

  const section = { margin: '28px 0 8px', paddingTop: 16, borderTop: '1px solid #e5e5e5' }

  return (
    <div>
      <div style={{ ...section, display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 12, flexWrap: 'wrap' }}>
        <Typography.Title level={5} style={{ margin: 0 }}>
          Hotspots — {shortName} by stage and category
        </Typography.Title>
        <Segmented<Tier>
          value={tier}
          onChange={setTier}
          options={[
            { value: 'tier1', label: 'Tier 1' },
            { value: 'tier2', label: 'Tier 2' },
          ]}
        />
      </div>
      <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
        {data.unit} per functional unit; darker cells contribute more. Flows without a value are not included (see
        Completeness).
      </Typography.Paragraph>
      <HotspotTable hotspot={data[tier]} total={data.total} unit={data.unit} />

      <div style={section}>
        <Typography.Title level={5} style={{ margin: 0 }}>
          Top contributors
        </Typography.Title>
      </div>
      <Table
        size="small"
        rowKey="activity_id"
        pagination={false}
        dataSource={data.top_contributors}
        columns={[
          { title: '#', width: 40, render: (_, __, i) => i + 1 },
          { title: 'Flow', render: (_, c) => link(c, 'review') },
          { title: 'Stage', dataIndex: 'stage', width: 180 },
          { title: 'Category', dataIndex: 'category', width: 220, render: (c: string | null) => c ?? 'Unclassified' },
          { title: `${data.unit} / FU`, align: 'right', width: 130, render: (_, c) => formatNumber(c.value) },
          {
            title: 'Share',
            width: 150,
            render: (_, c) => (
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <div style={{ flex: 1, height: 6, background: '#eee' }}>
                  <div style={{ width: `${Math.min(c.share * 100, 100)}%`, height: 6, background: '#3a7d5c' }} />
                </div>
                <span style={{ width: 44, textAlign: 'right' }}>{pct(c.share)}</span>
              </div>
            ),
          },
        ]}
      />

      <div style={section}>
        <Typography.Title level={5} style={{ margin: 0 }}>
          Completeness
        </Typography.Title>
      </div>
      <Typography.Paragraph style={{ marginBottom: 8 }}>
        {data.coverage.map((c, i) => (
          <span key={c.code}>
            {i > 0 && ' · '}
            {c.name}: {c.coverage.with_value} of {c.coverage.flows} flows ({Math.round(c.coverage.share * 100)}%)
          </span>
        ))}
      </Typography.Paragraph>
      {missingTotal === 0 ? (
        <Typography.Paragraph type="success">Every flow has a {shortName} value.</Typography.Paragraph>
      ) : (
        REASONS.filter((r) => data.missing[r]?.length).map((r) => (
          <div key={r} style={{ marginBottom: 12 }}>
            <Typography.Text strong>
              {data.missing[r]!.length} {MISSING_TEXT[r]}
            </Typography.Text>
            <Typography.Text type="secondary">
              {' '}
              — {r === 'not_matched' ? 'run the matching on the Upload page' : r === 'no_value' ? 'the factor has no value for this category' : 'fix on the Review page'}
            </Typography.Text>
            <div style={{ marginTop: 4, lineHeight: 1.9 }}>
              {data.missing[r]!.map((f, i) => (
                <span key={f.activity_id}>
                  {i > 0 && <Typography.Text type="secondary"> · </Typography.Text>}
                  {link(f, fixStep(r))}
                </span>
              ))}
            </div>
          </div>
        ))
      )}
    </div>
  )
}
