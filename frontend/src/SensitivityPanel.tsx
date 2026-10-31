import { useEffect, useState } from 'react'
import { Alert, Drawer, Table, Tooltip, Typography } from 'antd'
import {
  ApiError,
  getFlowSensitivity,
  getSensitivity,
  type FlowSensitivity,
  type Sensitivity,
  type SensitivityCategory,
  type SensitivityOption,
  type SensitivityResult,
} from './api'
import { formatNumber, MISSING_TEXT, SHORT_NAMES } from './format'
import { C } from './theme'
import Status from './Status'
import { SectionLabel } from './ui'

// 敏感性分析（S5，FR-31），结果页的 Sensitivity 标签：
// 如果某条 flow 不用现在的因子、改用 Agent 的第 2 / 第 3 个建议，总量会变多少？
// 列表 = 已算进结果的 flow 里变化最大的几条；点 flow 名字打开抽屉，看每个候选在每个指标下的结果。

const signedPct = (x: number) => {
  const v = Math.round(x * 1000) / 10
  return `${v > 0 ? '+' : v < 0 ? '−' : '±'}${Math.abs(v)}%`
}

// 换成某个候选后的结果：变化百分比；算不出时写原因（不当 0）
function ChangeText({ r }: { r: SensitivityResult | undefined }) {
  if (!r) return null
  if (r.missing) return <Typography.Text type="secondary">can’t compare ({MISSING_TEXT[r.missing]})</Typography.Text>
  if (r.change === null) return <span>{formatNumber(r.total ?? 0)}</span>
  return <span style={{ fontVariantNumeric: 'tabular-nums' }}>{signedPct(r.change)}</span>
}

const optionLabel = (o: SensitivityOption) =>
  o.current ? 'current' : o.rank ? `suggestion #${o.rank}` : 'chosen from the library'

function FlowDrawer({
  datapointId,
  activityId,
  onClose,
}: {
  datapointId: number
  activityId: number | null
  onClose: () => void
}) {
  const [data, setData] = useState<(FlowSensitivity & { categories: SensitivityCategory[] }) | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (activityId === null) return
    let active = true
    getFlowSensitivity(datapointId, activityId)
      .then((d) => active && setData(d))
      .catch((e: unknown) => active && setError(e instanceof ApiError ? e.message : 'Could not load this flow.'))
    return () => {
      active = false
    }
  }, [datapointId, activityId])

  const shown = data && data.activity_id === activityId ? data : null
  return (
    <Drawer open={activityId !== null} onClose={onClose} size={720} title={shown?.name ?? 'Sensitivity'} destroyOnHidden>
      {error && <Alert type="error" showIcon title={error} />}
      {shown && (
        <>
          <Typography.Paragraph type="secondary">
            {formatNumber(shown.quantity ?? 0)} {shown.unit ?? ''} · {shown.stage}
            {shown.counted ? '' : ' · not counted in the results yet (each total shows what this factor would add)'}
          </Typography.Paragraph>
          <Table<SensitivityOption>
            size="small"
            rowKey={(o) => o.factor.id}
            pagination={false}
            dataSource={shown.options}
            scroll={{ x: 260 + 150 * shown.categories.length }}
            columns={[
              {
                title: 'Factor',
                width: 260,
                fixed: 'left',
                render: (_, o) => (
                  <div>
                    <Typography.Text strong={o.current}>{o.factor.name}</Typography.Text>
                    <div style={{ fontSize: 12, color: C.muted }}>
                      {optionLabel(o)}
                      {o.confidence !== null ? ` · ${Math.round(o.confidence * 100)}%` : ''} · {o.factor.unit} ·{' '}
                      {o.factor.source}
                    </div>
                  </div>
                ),
              },
              ...shown.categories.map((c) => ({
                title: (
                  <span>
                    {SHORT_NAMES[c.code] ?? c.name}
                    <div style={{ fontSize: 12, fontWeight: 'normal', color: C.muted }}>{c.unit} / FU</div>
                  </span>
                ),
                key: c.code,
                width: 150,
                align: 'right' as const,
                render: (_: unknown, o: SensitivityOption) => {
                  const r = o.results[c.code]
                  return (
                    <div>
                      <div>{r?.total === null || r?.total === undefined ? '—' : formatNumber(r.total)}</div>
                      <div style={{ fontSize: 12 }}>{o.current ? <Typography.Text type="secondary">current</Typography.Text> : <ChangeText r={r} />}</div>
                    </div>
                  )
                },
              })),
            ]}
          />
          <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 12 }}>
            Each total keeps every other flow as it is and only swaps this flow’s factor. Nothing is saved — change the
            factor on the Review page if you want to use another one.
          </Typography.Paragraph>
        </>
      )}
    </Drawer>
  )
}

interface Props {
  datapointId: number
  category: string
  shortName: string
}

export default function SensitivityPanel({ datapointId, category, shortName }: Props) {
  const [data, setData] = useState<Sensitivity | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [open, setOpen] = useState<number | null>(null)

  useEffect(() => {
    let active = true
    getSensitivity(datapointId, category)
      .then((d) => active && setData(d))
      .catch((e: unknown) => active && setError(e instanceof ApiError ? e.message : 'Could not load the sensitivity analysis.'))
    return () => {
      active = false
    }
  }, [datapointId, category])

  if (error) return <Alert type="error" showIcon title={error} style={{ marginBottom: 16 }} />
  if (!data || data.category !== category) return null

  // 10/30 改写（用户：看不懂）：每条 flow 只回答一个问题——“换成 Agent 的其他建议，总量会变多少？”
  // 只列变化最大的那个建议 + 一句结论（值得再看 / 影响很小 / 几乎没影响）；所有建议和指标在点开的抽屉里
  const biggest = (f: FlowSensitivity) => {
    let best: { o: SensitivityOption; change: number } | null = null
    for (const o of f.options) {
      const c = o.current ? null : o.results[category]?.change
      if (c === null || c === undefined) continue
      if (!best || Math.abs(c) > Math.abs(best.change)) best = { o, change: c }
    }
    return best
  }
  const verdict = (x: number | null) =>
    x === null ? null : Math.abs(x) >= 0.05 ? (
      <Status tone="attention">Worth checking</Status>
    ) : Math.abs(x) >= 0.01 ? (
      <Status tone="idle">Small effect</Status>
    ) : (
      <Status tone="done">Almost no effect</Status>
    )
  return (
    <div>
      <SectionLabel style={{ marginBottom: 4 }}>Would a different factor change the result?</SectionLabel>
      <Typography.Paragraph type="secondary" style={{ fontSize: 13.5, maxWidth: 820 }}>
        For each flow, we swapped its factor for the agent’s other suggestions and recalculated the total {shortName}.
        If the total hardly moves, the choice does not matter much. If it moves by 5% or more, check that flow’s factor
        on the Review page. Click a flow for the details.
      </Typography.Paragraph>
      {data.flows.length === 0 ? (
        <Typography.Paragraph type="secondary">
          No counted flow has other suggestions to compare yet. Run the matching and accept factors on the Review page.
        </Typography.Paragraph>
      ) : (
        <Table<FlowSensitivity>
          size="small"
          rowKey="activity_id"
          pagination={false}
          dataSource={data.flows}
          tableLayout="fixed"
          scroll={{ x: 900 }}
          columns={[
            {
              title: 'Flow',
              width: '30%',
              render: (_, f) => (
                <div style={{ minWidth: 0 }}>
                  <Typography.Link onClick={() => setOpen(f.activity_id)} ellipsis>
                    {f.name}
                  </Typography.Link>
                  <div style={{ fontSize: 12.5, color: C.muted }}>{f.stage}</div>
                </div>
              ),
            },
            {
              title: 'Factor used now',
              width: '26%',
              render: (_, f) => (
                <Typography.Text ellipsis={{ tooltip: true }} style={{ width: '100%' }}>
                  {f.options.find((o) => o.current)?.factor.name ?? '—'}
                </Typography.Text>
              ),
            },
            {
              title: `If another suggestion were used`,
              width: '28%',
              render: (_, f) => {
                const b = biggest(f)
                if (!b)
                  return (
                    <Tooltip title={MISSING_TEXT[Object.values(f.options.find((o) => !o.current)?.results ?? {})[0]?.missing ?? 'unit_mismatch']}>
                      <span style={{ color: C.muted }}>Can’t compare</span>
                    </Tooltip>
                  )
                return (
                  <div style={{ minWidth: 0 }}>
                    <span style={{ fontVariantNumeric: 'tabular-nums', fontWeight: 600 }}>{signedPct(b.change)}</span>
                    <span style={{ color: C.muted }}> total {shortName}</span>
                    <Typography.Text
                      ellipsis={{ tooltip: b.o.factor.name }}
                      style={{ display: 'block', fontSize: 12.5, color: C.muted, width: '100%' }}
                    >
                      with {b.o.factor.name}
                    </Typography.Text>
                  </div>
                )
              },
            },
            {
              title: 'Verdict',
              width: '16%',
              render: (_, f) => verdict(biggest(f)?.change ?? null),
            },
          ]}
        />
      )}
      <FlowDrawer datapointId={datapointId} activityId={open} onClose={() => setOpen(null)} />
    </div>
  )
}
