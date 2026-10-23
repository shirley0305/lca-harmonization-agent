import { Select, Table, Tooltip, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import type { Activity, Mapping } from './api'
import { categoryLabel, formatAmount, formatCell } from './format'
import Status from './Status'
import { C } from './theme'
import { FlowTypeBadge, Mono } from './ui'

// 导入后的活动清单（#7；10/23 照“舒适版”效果图）：Type / Activity / Stage / Category / Amount / Unit / Factor。
// 阶段对应不上 Goal & Scope 的、单位认不出的、还没分类的，用琥珀色小字标出来，让研究员去处理。

// 悬停卡片：白底 + 细边框 + 柔和阴影，限制宽度让长名字换行
const card = {
  color: C.surface,
  placement: 'topLeft' as const,
  styles: {
    container: {
      color: C.ink,
      fontSize: 13,
      lineHeight: 1.5,
      maxWidth: 420,
      padding: '8px 12px',
      border: `1px solid ${C.line}`,
      borderRadius: 8,
      boxShadow: '0 6px 16px rgba(20, 61, 51, 0.08)',
    },
  },
}

// 数量：显示标准化后的值（和因子库同一写法）；和文件里写的不一样时，悬停看原值，方便回 Excel 核对
function Amount({ a }: { a: Activity }) {
  const value = a.std_unit === null ? a.quantity : a.std_quantity
  const original = `${formatCell(a.quantity)} ${a.unit ?? ''}`.trim()
  const shown = `${formatCell(value)} ${a.std_unit ?? a.unit ?? ''}`.trim()
  const text = <Mono>{formatAmount(value)}</Mono>
  return original !== shown ? <Tooltip title={`In the file: ${original}`}>{text}</Tooltip> : text
}

function UnitCell({ a }: { a: Activity }) {
  if (a.std_unit === null && a.unit) {
    return (
      <Tooltip title="Unit not recognised; kept as written">
        <span>
          <Status tone="attention" size={12} weight={500}>
            {a.unit} · unknown unit
          </Status>
        </span>
      </Tooltip>
    )
  }
  return <Mono muted style={{ whiteSpace: 'nowrap' }}>{(a.std_unit ?? a.unit ?? '').replace('*', '·')}</Mono>
}

// 因子：状态（Matched / No factor / Failed / Not matched）；悬停看 Agent 选的因子、Top-3 和理由
function FactorCell({ mapping }: { mapping?: Mapping }) {
  if (!mapping) return <Status tone="idle" weight={500}>Not matched</Status>
  if (mapping.no_suggestion) {
    return (
      <Tooltip title="The request failed; run the matching again.">
        <span>
          <Status tone="error">No suggestion</Status>
        </span>
      </Tooltip>
    )
  }
  if (mapping.no_suitable_factor || !mapping.chosen) {
    return (
      <Tooltip title="None of the candidate factors describes this activity.">
        <span>
          <Status tone="attention">No suitable factor</Status>
        </span>
      </Tooltip>
    )
  }
  const details = (
    <div>
      <div style={{ fontWeight: 600, marginBottom: 6 }}>{mapping.chosen.name}</div>
      <ol style={{ margin: 0, paddingLeft: 18 }}>
        {mapping.suggestions.map((s) => (
          <li key={s.rank} style={{ marginBottom: 4 }}>
            {s.factor.name} ({s.factor.unit}, {s.factor.geography ?? '—'}, {s.factor.source}) · {Math.round(s.confidence * 100)}%
            <div style={{ color: C.muted }}>{s.reason}</div>
          </li>
        ))}
      </ol>
    </div>
  )
  return (
    <Tooltip title={details} {...card}>
      <span>
        <Status tone="done">Matched</Status>
      </span>
    </Tooltip>
  )
}

interface Props {
  activities: Activity[]
  // 有匹配结果时显示 Factor 列
  mappings?: Mapping[]
  // 有类别清单时 Category 是下拉框，可手动改
  categories?: string[]
  onCategoryChange?: (activity: Activity, category: string | null) => void
}

export default function ActivityTable({ activities, categories, onCategoryChange, mappings }: Props) {
  const byActivity = new Map((mappings ?? []).map((m) => [m.activity_id, m]))
  const columns: TableColumnsType<Activity> = [
    {
      title: 'Type',
      dataIndex: 'flow_type',
      width: 100,
      render: (t: string | null) => <FlowTypeBadge type={t} />,
    },
    {
      title: 'Activity',
      dataIndex: 'name',
      // 太长显示省略号；只有真被截断时，鼠标移上去才显示全名（Typography 会自己检测）
      render: (name: string, a) => (
        <Typography.Text
          strong
          style={{ fontWeight: 500 }}
          ellipsis={{ tooltip: { title: a.source_row ? `${name} (row ${a.source_row} in the file)` : name, ...card } }}
        >
          {name}
        </Typography.Text>
      ),
    },
    {
      title: 'Stage',
      dataIndex: 'stage',
      width: 160,
      render: (stage: string | null, a) =>
        a.stage_id === null ? (
          <Tooltip title="Not one of the stages in the goal and scope">
            <span>
              <Status tone="attention" weight={500}>
                {stage ?? 'none'}
              </Status>
            </span>
          </Tooltip>
        ) : (
          <Typography.Text type="secondary" ellipsis={{ tooltip: stage }} style={{ color: C.soft }}>
            {stage}
          </Typography.Text>
        ),
    },
    {
      title: 'Category',
      key: 'category',
      width: 170,
      render: (_: unknown, a: Activity) =>
        categories ? (
          <Select
            variant="borderless"
            size="small"
            aria-label={`Category of ${a.name}`}
            style={{ width: '100%', marginLeft: -7, color: C.soft }}
            popupMatchSelectWidth={false}
            suffixIcon={null}
            // 还没分类的标琥珀色，提醒研究员
            placeholder={<span style={{ color: C.amber }}>Not classified</span>}
            value={a.category ?? undefined}
            labelRender={({ value }) => <span style={{ color: C.soft }}>{categoryLabel(String(value))}</span>}
            allowClear
            options={categories.map((c) => ({ value: c, label: c }))}
            onChange={(c?: string) => onCategoryChange?.(a, c ?? null)}
          />
        ) : (
          <span style={{ color: a.category ? C.soft : C.amber }}>{a.category ? categoryLabel(a.category) : 'Not classified'}</span>
        ),
    },
    {
      title: 'Amount',
      key: 'amount',
      width: 110,
      align: 'right',
      render: (_: unknown, a: Activity) => <Amount a={a} />,
    },
    { title: 'Unit', key: 'unit', width: 110, ellipsis: true, render: (_: unknown, a: Activity) => <UnitCell a={a} /> },
  ]
  if (mappings && mappings.length > 0) {
    columns.push({
      title: 'Factor',
      key: 'factor',
      width: 160,
      render: (_: unknown, a: Activity) => <FactorCell mapping={byActivity.get(a.id)} />,
    })
  }
  return (
    <Table<Activity>
      rowKey="id"
      columns={columns}
      dataSource={activities}
      // fixed：严格按每列设定的宽度排（长名字显示省略号，悬停看全名）；屏幕放不下时左右滚动
      tableLayout="fixed"
      scroll={{ x: 960 }}
      pagination={{ pageSize: 50, hideOnSinglePage: true }}
    />
  )
}
