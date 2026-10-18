import { Select, Table, Tag, Tooltip, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import type { Activity, Mapping } from './api'
import { formatCell } from './format'

// 导入后的活动清单（#7）：每一行 = 一个 flow 在一个阶段里的量。
// 阶段对应不上 Goal & Scope 的、单位认不出的，用橙色标出来，让研究员去处理。

// 全名提示：白底卡片 + 细边框 + 柔和阴影（和图例等卡片同一风格），限制宽度让长名字换行
const nameTooltip = {
  color: '#fff',
  placement: 'topLeft' as const,
  styles: {
    container: {
      color: 'rgba(0, 0, 0, 0.85)',
      fontSize: 13,
      lineHeight: 1.5,
      maxWidth: 360,
      padding: '8px 12px',
      border: '1px solid #e5e7eb',
      borderRadius: 6,
      boxShadow: '0 6px 16px rgba(0, 0, 0, 0.08)',
    },
  },
}

const baseColumns: TableColumnsType<Activity> = [
  { title: 'Row', dataIndex: 'source_row', width: 64 }, // Excel 行号，方便回去核对
  // 给活动名一个宽度：其他列都是固定宽度，不给的话加了 Category 列后它会被挤成 0
  {
    title: 'Activity',
    dataIndex: 'name',
    width: 280,
    // 太长显示省略号；只有真被截断时，鼠标移上去才显示全名（Typography 会自己检测）
    render: (name: string) => (
      <Typography.Text ellipsis={{ tooltip: { title: name, ...nameTooltip } }}>{name}</Typography.Text>
    ),
  },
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

// 因子匹配（#8）的建议：第 1 名 + 置信度；悬停看 Top-3 和理由。没有合适因子 / 没给出建议用标签标出来
function SuggestedFactor({ mapping }: { mapping?: Mapping }) {
  if (!mapping) return <Typography.Text type="secondary">—</Typography.Text>
  if (mapping.no_suggestion) {
    return (
      <Tooltip title="The request failed; run the matching again.">
        <Tag color="red">No suggestion</Tag>
      </Tooltip>
    )
  }
  if (mapping.no_suitable_factor || !mapping.chosen) {
    return (
      <Tooltip title="None of the candidate factors describes this activity.">
        <Tag color="orange">No suitable factor</Tag>
      </Tooltip>
    )
  }
  const top = mapping.suggestions[0]
  const details = (
    <ol style={{ margin: 0, paddingLeft: 18 }}>
      {mapping.suggestions.map((s) => (
        <li key={s.rank} style={{ marginBottom: 4 }}>
          <strong>{s.factor.name}</strong> ({s.factor.unit}, {s.factor.geography ?? '—'}, {s.factor.source}) ·{' '}
          {Math.round(s.confidence * 100)}%
          <div style={{ opacity: 0.75 }}>{s.reason}</div>
        </li>
      ))}
    </ol>
  )
  return (
    <Tooltip title={details} {...nameTooltip} styles={{ container: { ...nameTooltip.styles.container, maxWidth: 480 } }}>
      <span style={{ display: 'flex', gap: 6, alignItems: 'center', minWidth: 0 }}>
        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
          {mapping.chosen.name}
        </span>
        {top && <Tag style={{ marginInlineEnd: 0 }}>{Math.round(top.confidence * 100)}%</Tag>}
      </span>
    </Tooltip>
  )
}

interface Props {
  activities: Activity[]
  // 有匹配结果时显示 Suggested factor 列
  mappings?: Mapping[]
  // 有类别清单时显示 Category 列（下拉框，可手动改）
  categories?: string[]
  onCategoryChange?: (activity: Activity, category: string | null) => void
}

export default function ActivityTable({ activities, categories, onCategoryChange, mappings }: Props) {
  const columns = [...baseColumns]
  if (mappings && mappings.length > 0) {
    const byActivity = new Map(mappings.map((m) => [m.activity_id, m]))
    columns.splice(3, 0, {
      title: 'Suggested factor',
      key: 'factor',
      width: 320,
      render: (_: unknown, a: Activity) => <SuggestedFactor mapping={byActivity.get(a.id)} />,
    })
  }
  if (categories) {
    columns.splice(3, 0, {
      title: 'Category',
      key: 'category',
      width: 290,
      render: (_: unknown, a: Activity) => (
        <Select
          size="small"
          aria-label={`Category of ${a.name}`}
          style={{ width: '100%' }}
          // 还没分类的标橙色，提醒研究员
          status={a.category === null ? 'warning' : undefined}
          placeholder="Not classified"
          value={a.category ?? undefined}
          allowClear
          options={categories.map((c) => ({ value: c, label: c }))}
          onChange={(c?: string) => onCategoryChange?.(a, c ?? null)}
        />
      ),
    })
  }
  return (
    <Table<Activity>
      size="small"
      bordered
      rowKey="id"
      columns={columns}
      dataSource={activities}
      // fixed：严格按每列设定的宽度排（长名字显示省略号，悬停看全名）；
      // 总宽度 = 各列宽度之和，屏幕放不下时左右滚动
      tableLayout="fixed"
      scroll={{ x: columns.reduce((sum, c) => sum + (Number(c.width) || 0), 0) }}
      pagination={{ pageSize: 50, hideOnSinglePage: true }}
    />
  )
}
