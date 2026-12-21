import { Select, Table, Tooltip, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import type { Activity, DataIssue, Mapping } from './api'
import { categoryLabel, formatAmount, formatCell, ghgShort } from './format'
import Status from './Status'
import { C } from './theme'
import Icon from './Icon'
import { FlowTypeBadge, Mono } from './ui'
import { useCanEdit } from './user'

// 导入后的活动清单（#7；10/23 照“舒适版”效果图）：Type / Activity / Stage / Category / Amount / Unit / Factor。
// 阶段对应不上 Goal & Scope 的、单位认不出的、还没分类的，用琥珀色小字标出来，让研究员去处理。
// 自动发现的数据问题（FR-16）：活动名下面阶段后面加琥珀色小字（问题的短标题），悬停看原因。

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

// 数量：显示标准化后的值（和因子库同一写法）；和文件里写的不一样时，悬停看原值，方便回 Excel 核对。
// 从计算表导入的（第 6 项）：数字后面一个 ƒx，点开看这个数量是怎么算出来的
function Amount({ a, onShowDerivation }: { a: Activity; onShowDerivation?: (a: Activity) => void }) {
  const value = a.std_unit === null ? a.quantity : a.std_quantity
  const original = `${formatCell(a.quantity)} ${a.unit ?? ''}`.trim()
  const shown = `${formatCell(value)} ${a.std_unit ?? a.unit ?? ''}`.trim()
  const text = <Mono style={{ whiteSpace: 'nowrap' }}>{formatAmount(value)}</Mono> // 数字不折行
  const amount = original !== shown ? <Tooltip title={`In the file: ${original}`}>{text}</Tooltip> : text
  if (!onShowDerivation) return amount
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
      {amount}
      <Tooltip title="How this quantity was worked out">
        <button
          type="button"
          aria-label={`How the quantity of ${a.name} was worked out`}
          onClick={() => onShowDerivation(a)}
          style={{
            border: 0,
            borderBottom: `1px dashed ${C.leaf}`,
            padding: 0,
            background: 'transparent',
            color: C.leaf,
            fontFamily: 'inherit',
            fontSize: 12,
            fontWeight: 600,
            fontStyle: 'italic',
            lineHeight: 1.2,
            cursor: 'pointer',
          }}
        >
          ƒx
        </button>
      </Tooltip>
    </span>
  )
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
  // 长单位（如 metric ton·km）在空格处折成两行，完整显示（10/28 修：以前被截成 “metric t…”，悬停也看不到）
  return <Mono muted style={{ display: 'inline-block', lineHeight: 1.35 }}>{(a.std_unit ?? a.unit ?? '').replace('*', '·')}</Mono>
}

// 活动名下面的数据问题（FR-16）：一条写短标题，几条写 “N data issues”；悬停列出每条的标题和原因
function IssueNote({ issues }: { issues: DataIssue[] }) {
  const label = issues.length === 1 ? issues[0].title : `${issues.length} data issues`
  const details = (
    <div>
      {issues.map((i) => (
        <div key={i.type} style={{ marginBottom: 4 }}>
          <div style={{ fontWeight: 600 }}>{i.title}</div>
          <div style={{ color: C.muted }}>{i.message}</div>
        </div>
      ))}
      <div style={{ color: C.muted, marginTop: 6 }}>See Data checks to fix or mark as OK.</div>
    </div>
  )
  return (
    <Tooltip title={details} {...card}>
      <span style={{ display: 'inline-flex', minWidth: 0 }}>
        <Status tone="attention" size={12.5} weight={500}>
          {label}
        </Status>
      </span>
    </Tooltip>
  )
}

// 因子：状态（Accepted / Suggested / No factor / Failed / Not matched）；悬停看 Agent 选的因子、Top-3 和理由
// 12/21 用户：没审核的也写 Matched，和 Match & review 的 Accepted 意思不一样 → 审核过的写 Accepted（绿），只是建议的写 Suggested（灰）
function FactorCell({ mapping }: { mapping?: Mapping }) {
  if (!mapping) return <Status tone="idle" weight={500}>Not matched</Status>
  if (mapping.status === 'rejected') return <Status tone="idle" weight={500}>No factor (confirmed)</Status>
  if (mapping.no_suggestion) {
    return (
      <Tooltip title="The request failed; run the matching again.">
        <span>
          <Status tone="error">No suggestion</Status>
        </span>
      </Tooltip>
    )
  }
  if (!mapping.chosen || (mapping.status !== 'approved' && mapping.no_suitable_factor)) {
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
        {mapping.status === 'approved' ? (
          <Status tone="done">Accepted</Status>
        ) : (
          <Status tone="idle" weight={500}>
            Suggested
          </Status>
        )}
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
  // FR-35：GHG scope 的选项；有就在类别下面显示一行可以改的 GHG scope
  ghgScopes?: { code: string; label: string }[]
  onGhgScopeChange?: (activity: Activity, code: string | null) => void
  // 每条活动还没处理的数据问题（FR-16）；没有就不显示
  issues?: Map<number, DataIssue[]>
  // 第 6 项：哪些文件是计算表（数量能看推算过程）；点 ƒx 时调用
  derivedFiles?: Set<number>
  onShowDerivation?: (activity: Activity) => void
  // 12/16（方案 C）：Category 列标题旁的分类菜单（Inventory 页传 AgentRunPanel）
  categoryAction?: React.ReactNode
}

// 类别下面一行小字：GHG scope（FR-35）。浅灰、无边框，点开是下拉框；规则拿不准的标琥珀色 “check”，
// 研究员改过的旁边一个绿色小点（和 DQR 分一样）。不单独占一列：活动表已经很满（11/3）
function GhgScopeCell({
  a,
  options,
  onChange,
  canEdit,
}: {
  a: Activity
  options?: { code: string; label: string }[]
  onChange?: (activity: Activity, code: string | null) => void
  canEdit: boolean
}) {
  const g = a.ghg_scope
  if (!g) return null
  const text = (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, minWidth: 0, maxWidth: '100%', fontSize: 12.5 }}>
      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: C.muted }}>{ghgShort(g.code)}</span>
      {!g.sure && <span style={{ color: C.amber, fontWeight: 500, flex: 'none' }}>· check</span>}
      {g.by === 'researcher' && (
        <span aria-label="edited" style={{ width: 6, height: 6, borderRadius: '50%', background: C.leaf, flex: 'none' }} />
      )}
    </span>
  )
  return (
    <Tooltip title={`${g.label}. ${g.reason}${g.by === 'researcher' ? ' (set by the researcher)' : ''}`} mouseEnterDelay={0.3}>
      <div style={{ fontSize: 12.5, color: C.muted, marginTop: 4, paddingLeft: 11, minWidth: 0 }}>
        {options && canEdit && onChange ? (
          <Select
            variant="borderless"
            size="small"
            aria-label={`GHG scope of ${a.name}`}
            value={g.code}
            popupMatchSelectWidth={false}
            style={{ width: 'calc(100% + 22px)', marginLeft: -11, marginRight: -11, fontSize: 12.5 }}
            labelRender={() => text}
            suffixIcon={null}
            options={[
              ...options.map((o) => ({ value: o.code, label: o.label })),
              ...(g.by === 'researcher' ? [{ value: '__rule', label: 'Use the suggested scope' }] : []),
            ]}
            onChange={(code: string) => onChange(a, code === '__rule' ? null : code)}
          />
        ) : (
          text
        )}
      </div>
    </Tooltip>
  )
}

export default function ActivityTable({
  activities,
  categories,
  onCategoryChange,
  ghgScopes,
  onGhgScopeChange,
  mappings,
  issues,
  derivedFiles,
  onShowDerivation, categoryAction }: Props) {
  const canEdit = useCanEdit()
  const byActivity = new Map((mappings ?? []).map((m) => [m.activity_id, m]))
  const columns: TableColumnsType<Activity> = [
    {
      title: 'Type',
      dataIndex: 'flow_type',
      width: 92,
      render: (t: string | null) => <FlowTypeBadge type={t} />,
    },
    {
      title: 'Activity',
      dataIndex: 'name',
      // 第一行活动名（最多两行，再长显示省略号，悬停看全名）；下面一行浅灰阶段名
      // 10/28 修：阶段以前单独一列，挤得类别、单位都显示不全；现在放到活动名下面（和审核页列表一样）
      render: (name: string, a) => (
        <div>
          <Typography.Paragraph
            strong
            style={{ fontWeight: 500, margin: 0, wordBreak: 'normal', overflowWrap: 'normal' }}
            ellipsis={{ rows: 2, tooltip: { title: a.source_row ? `${name} (row ${a.source_row} in the file)` : name, ...card } }}
          >
            {name}
          </Typography.Paragraph>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
            {a.stage_id === null ? (
              <Tooltip title="Not one of the stages in the goal and scope">
                <span>
                  <Status tone="attention" size={12.5} weight={500}>
                    {a.stage ?? 'No stage'}
                  </Status>
                </span>
              </Tooltip>
            ) : (
              <Typography.Text type="secondary" ellipsis={{ tooltip: a.stage }} style={{ fontSize: 13, minWidth: 0 }}>
                {a.stage}
              </Typography.Text>
            )}
            {issues?.get(a.id) && <IssueNote issues={issues.get(a.id)!} />}
          </div>
        </div>
      ),
    },
    {
      title: categoryAction ? (
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
          Category {categoryAction}
        </span>
      ) : (
        'Category'
      ),
      key: 'category',
      width: 232,
      render: (_: unknown, a: Activity) => (
        <div style={{ minWidth: 0 }}>
        {categories ? (
          // 浅灰底 + 小箭头：一眼看出是可以改的下拉框（10/28 修：以前无边框、无箭头，看起来像普通文字）
          <Select
            variant="filled"
            size="small"
            disabled={!canEdit} // 审核人只能看分类，不能改（10/31 登录）
            aria-label={`Category of ${a.name}`}
            style={{ width: '100%', color: C.soft }}
            popupMatchSelectWidth={false}
            suffixIcon={
              <span style={{ color: C.muted, display: 'flex' }}>
                <Icon name="chevron" size={14} />
              </span>
            }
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
        )}
          <GhgScopeCell a={a} options={ghgScopes} onChange={onGhgScopeChange} canEdit={canEdit} />
        </div>
      ),
    },
    {
      title: 'Amount',
      key: 'amount',
      width: 128,
      align: 'right',
      render: (_: unknown, a: Activity) => (
        <Amount
          a={a}
          onShowDerivation={
            onShowDerivation && a.source_file_id !== null && derivedFiles?.has(a.source_file_id) ? onShowDerivation : undefined
          }
        />
      ),
    },
    { title: 'Unit', key: 'unit', width: 116, render: (_: unknown, a: Activity) => <UnitCell a={a} /> },
  ]
  if (mappings && mappings.length > 0) {
    columns.push({
      title: 'Factor',
      key: 'factor',
      width: 148,
      render: (_: unknown, a: Activity) => <FactorCell mapping={byActivity.get(a.id)} />,
    })
  }
  return (
    <Table<Activity>
      rowKey="id"
      columns={columns}
      dataSource={activities}
      // fixed：严格按每列设定的宽度排（长名字显示省略号，悬停看全名）；屏幕放不下时左右滚动。
      // 最小宽度 890：1280 宽的窗口正好放下所有列（Activity 约 140，名字最多两行）；再窄就左右滑
      tableLayout="fixed"
      scroll={{ x: 890 }}
      pagination={{ pageSize: 50, hideOnSinglePage: true }}
    />
  )
}
