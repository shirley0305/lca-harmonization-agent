import { useEffect, useState } from 'react'
import { Alert, Drawer, Table, Typography } from 'antd'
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

// 敏感性分析（S5，FR-31），显示在结果页“解读”下面：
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
                    <div style={{ fontSize: 12, color: '#888' }}>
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
                    <div style={{ fontSize: 12, fontWeight: 'normal', color: '#888' }}>{c.unit} / FU</div>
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

  const maxSwing = Math.max(...data.flows.map((f) => f.swing[category] ?? 0), 0)
  return (
    <div>
      <div style={{ margin: '28px 0 8px', paddingTop: 16, borderTop: '1px solid #e5e5e5' }}>
        <Typography.Title level={5} style={{ margin: 0 }}>
          Sensitivity — how much does the factor choice matter?
        </Typography.Title>
      </div>
      <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
        The change in the total {shortName} if a flow used the agent’s other suggestions instead of the current factor.
        Flows with large changes are worth a second look. Click a flow to see every impact category.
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
          columns={[
            { title: '#', width: 40, render: (_, __, i) => i + 1 },
            {
              title: 'Flow',
              render: (_, f) => (
                <div>
                  <Typography.Link onClick={() => setOpen(f.activity_id)}>{f.name}</Typography.Link>
                  <div style={{ fontSize: 12, color: '#888' }}>{f.stage}</div>
                </div>
              ),
            },
            {
              title: 'Current factor',
              width: 260,
              render: (_, f) => f.options.find((o) => o.current)?.factor.name ?? '—',
            },
            {
              title: 'Other suggestions',
              width: 320,
              render: (_, f) =>
                f.options
                  .filter((o) => !o.current)
                  .map((o) => (
                    <div key={o.factor.id} style={{ display: 'flex', justifyContent: 'space-between', gap: 12 }}>
                      <Typography.Text ellipsis={{ tooltip: o.factor.name }} style={{ maxWidth: 200 }}>
                        {o.rank ? `#${o.rank} ` : ''}
                        {o.factor.name}
                      </Typography.Text>
                      <ChangeText r={o.results[category]} />
                    </div>
                  )),
            },
            {
              title: 'Largest change',
              width: 150,
              render: (_, f) => {
                const s = f.swing[category] ?? 0
                return (
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <div style={{ flex: 1, height: 6, background: '#eee' }}>
                      <div style={{ width: `${maxSwing ? (s / maxSwing) * 100 : 0}%`, height: 6, background: '#c27c2c' }} />
                    </div>
                    <span style={{ width: 52, textAlign: 'right' }}>{`${Math.round(s * 1000) / 10}%`}</span>
                  </div>
                )
              },
            },
          ]}
        />
      )}
      <FlowDrawer datapointId={datapointId} activityId={open} onClose={() => setOpen(null)} />
    </div>
  )
}
