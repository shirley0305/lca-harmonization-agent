import { useEffect, useState } from 'react'
import { Alert, Button, Empty, Progress, Space, Spin, Table, Tooltip, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { ApiError, getDashboard, type DashboardRow } from './api'
import { formatNumber, NEXT_STEP, SHORT_NAMES } from './format'
import Status from './Status'
import { NUM } from './theme'

// Dashboard（M7，FR-32）：每个 datapoint 一行——LCA 四步走到哪了、主要结果是多少。
// 数字都来自各页面同一套计算（后端 app/api/dashboard.py），点 Open 跳到下一步要做的页面。

interface Props {
  onOpen: (row: DashboardRow, step: number) => void
}

export default function DashboardPage({ onOpen }: Props) {
  const [rows, setRows] = useState<DashboardRow[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    getDashboard()
      .then(setRows)
      .catch((e) => setError(e instanceof ApiError ? e.message : 'Could not load the dashboard.'))
  }, [])

  if (error) return <Alert style={{ marginTop: 24 }} type="error" showIcon title={error} />
  if (rows === null) return <Spin style={{ marginTop: 48, display: 'block' }} description="Loading…" />
  if (rows.length === 0)
    return (
      <Empty
        style={{ marginTop: 48 }}
        description="No datapoints yet. Create a project and a datapoint in the side bar (+ New)."
      />
    )

  const columns: TableColumnsType<DashboardRow> = [
    {
      title: 'Datapoint',
      key: 'name',
      render: (_, r) => (
        <Space orientation="vertical" size={0}>
          <Typography.Text strong>{r.datapoint_name}</Typography.Text>
          <Typography.Text type="secondary">{r.project_name}</Typography.Text>
        </Space>
      ),
    },
    {
      title: 'Goal & scope',
      key: 'goal',
      width: 130,
      onHeaderCell: () => ({ style: { whiteSpace: 'nowrap' } }),
      render: (_, r) =>
        r.goal_scope_complete ? (
          <Tooltip title={r.functional_unit}>
            <span>
              <Status tone="done">Set</Status>
            </span>
          </Tooltip>
        ) : (
          <Status tone="attention">Not set</Status>
        ),
    },
    {
      title: 'Inventory',
      key: 'inventory',
      width: 170,
      render: (_, r) =>
        r.activities ? (
          <span style={{ whiteSpace: 'nowrap' }}>
            {r.activities} activities
            <Typography.Text type="secondary">
              {' '}
              · {r.files} {r.files === 1 ? 'file' : 'files'}
            </Typography.Text>
          </span>
        ) : (
          <Typography.Text type="secondary">No activities</Typography.Text>
        ),
    },
    {
      title: 'Factors reviewed',
      key: 'review',
      width: 220,
      render: (_, r) => {
        if (!r.activities) return <Typography.Text type="secondary">—</Typography.Text>
        const share = Math.round((r.reviewed / r.activities) * 100)
        const notMatched = r.activities - r.matched
        return (
          <Space orientation="vertical" size={0} style={{ width: '100%' }}>
            <Progress percent={share} size="small" aria-label={`${r.datapoint_name} reviewed`} />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {r.reviewed} of {r.activities} reviewed
              {r.to_review ? ` · ${r.to_review} to review` : ''}
              {notMatched ? ` · ${notMatched} not matched` : ''}
            </Typography.Text>
          </Space>
        )
      },
    },
    {
      title: 'Result per functional unit',
      key: 'result',
      render: (_, r) => {
        const h = r.headline
        if (!h) return <Typography.Text type="secondary">—</Typography.Text>
        // 一条都没算进去时不显示 0（不是“排放为 0”，而是还没有结果）
        if (h.counted === 0)
          return (
            <Typography.Text type="secondary">
              No flows counted yet ({SHORT_NAMES[h.code] ?? h.name}, 0 of {h.flows})
            </Typography.Text>
          )
        return (
          <Space orientation="vertical" size={0}>
            <span>
              <Typography.Text strong style={NUM}>{formatNumber(h.per_fu)}</Typography.Text> {h.unit}
              {h.reference_unit ? ` / ${h.reference_unit}` : ''}
            </span>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {SHORT_NAMES[h.code] ?? h.name} · {h.counted} of {h.flows} flows counted
            </Typography.Text>
          </Space>
        )
      },
    },
    {
      title: 'Next',
      key: 'next',
      render: (_, r) => {
        const next = NEXT_STEP[r.next_step]
        return (
          <Space>
            <Typography.Text>{next.text}</Typography.Text>
            <Button size="small" onClick={() => onOpen(r, next.step)} aria-label={`Open ${r.datapoint_name}`}>
              Open
            </Button>
          </Space>
        )
      },
    },
  ]

  return (
    <Space orientation="vertical" size="small" style={{ width: '100%' }}>
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        Results show GWP100 per functional unit (or the first impact category when GWP100 is not chosen), the same
        figure as on the results page.
      </Typography.Text>
      <Table<DashboardRow> rowKey="datapoint_id" columns={columns} dataSource={rows} pagination={false} />
    </Space>
  )
}
