import { useEffect, useState } from 'react'
import { Alert, Drawer, Table, Typography } from 'antd'
import {
  ApiError,
  getFlowSensitivity,
  type FlowSensitivity,
  type SensitivityCategory,
  type SensitivityOption,
  type SensitivityResult,
} from './api'
import { formatNumber, MISSING_TEXT, SHORT_NAMES, signedPct } from './format'
import { C } from './theme'

// 敏感性分析（S5，FR-31）：如果某条 flow 不用现在的因子、改用 Agent 的第 2 / 第 3 个建议，总量会变多少？
// 11/3 起列表并进结果页的 Reliability 标签（ReliabilityPanel 的 “Other factor” 列）；这里是点开后的抽屉：
// 每个候选在每个指标下的结果。


// 换成某个候选后的结果：变化百分比；算不出时写原因（不当 0）
function ChangeText({ r }: { r: SensitivityResult | undefined }) {
  if (!r) return null
  if (r.missing) return <Typography.Text type="secondary">can’t compare ({MISSING_TEXT[r.missing]})</Typography.Text>
  if (r.change === null) return <span>{formatNumber(r.total ?? 0)}</span>
  return <span style={{ fontVariantNumeric: 'tabular-nums' }}>{signedPct(r.change)}</span>
}

const optionLabel = (o: SensitivityOption) =>
  o.current ? 'current' : o.rank ? `suggestion #${o.rank}` : 'chosen from the library'

export function SensitivityDrawer({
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
            factor on the Match & review page if you want to use another one.
          </Typography.Paragraph>
        </>
      )}
    </Drawer>
  )
}
