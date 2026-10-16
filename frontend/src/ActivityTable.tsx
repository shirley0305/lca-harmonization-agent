import { Table, Tag, Tooltip } from 'antd'
import type { TableColumnsType } from 'antd'
import type { Activity } from './api'
import { formatCell } from './format'

// 导入后的活动清单（#7）：每一行 = 一个 flow 在一个阶段里的量。
// 阶段对应不上 Goal & Scope 的、单位认不出的，用橙色标出来，让研究员去处理。

const columns: TableColumnsType<Activity> = [
  { title: 'Row', dataIndex: 'source_row', width: 64 }, // Excel 行号，方便回去核对
  { title: 'Activity', dataIndex: 'name', ellipsis: true },
  {
    title: 'Type',
    dataIndex: 'flow_type',
    width: 90,
    render: (t: string | null) => (t ? <Tag color={t === 'input' ? 'blue' : 'purple'}>{t}</Tag> : null),
  },
  {
    title: 'Quantity',
    dataIndex: 'quantity',
    width: 120,
    align: 'right',
    render: (q: number | null) => formatCell(q),
  },
  { title: 'Unit', dataIndex: 'unit', width: 110 },
  {
    // 单位标准化（#7）：统一成因子库的写法，只换算量级（如 500 Wh → 0.5 kWh）
    title: 'Standardised',
    key: 'std',
    width: 170,
    render: (_: unknown, a: Activity) =>
      a.std_unit === null ? (
        a.unit ? (
          <Tooltip title="Unit not recognised; kept as written">
            <Tag color="orange">unknown unit</Tag>
          </Tooltip>
        ) : null
      ) : (
        `${formatCell(a.std_quantity)} ${a.std_unit}`
      ),
  },
  {
    title: 'Stage',
    dataIndex: 'stage',
    width: 200,
    render: (stage: string | null, a: Activity) =>
      a.stage_id === null ? (
        <Tooltip title="Not one of the stages in the goal and scope">
          <Tag color="orange">{stage ?? 'none'}</Tag>
        </Tooltip>
      ) : (
        stage
      ),
  },
]

export default function ActivityTable({ activities }: { activities: Activity[] }) {
  return (
    <Table<Activity>
      size="small"
      bordered
      rowKey="id"
      columns={columns}
      dataSource={activities}
      pagination={{ pageSize: 50, hideOnSinglePage: true }}
    />
  )
}
