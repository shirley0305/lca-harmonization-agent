import { useState } from 'react'
import { Alert, Button, InputNumber, Select, Space, Table, Tooltip, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import type { ColumnGuess, ColumnGuessResult, ColumnMapping } from './api'
import { columnLetter } from './format'
import Status from './Status'
import { C } from './theme'

// 表头识别 + 列映射（#7 ①，FR-03，Detailed Design Page 1）：
// 系统认不出版式的表，先确认表头在第几行、每一列是什么，再导入。拿不准的列标橙色。

const ROLE_NAMES: Record<string, string> = {
  name: 'Activity name',
  quantity: 'Quantity',
  unit: 'Unit',
  stage: 'Life cycle stage',
  process: 'Process',
  flow_type: 'Input / output',
  ignore: 'Ignore',
}
const REQUIRED = ['name', 'quantity']

interface Props {
  guess: ColumnGuessResult
  sample: Record<number, string> // 列号 → 表头下面第一个值（帮研究员认列）
  datapointName?: string // 没选 datapoint 时不能导入
  importing: boolean
  onHeaderRowChange: (row: number) => void
  onImport: (mapping: ColumnMapping) => void
}

export default function ColumnMappingCard({
  guess,
  sample,
  datapointName,
  importing,
  onHeaderRowChange,
  onImport,
}: Props) {
  // 研究员的选择；换了表头行（guess 变了）时由父组件用 key 重新挂载
  const [roles, setRoles] = useState<Record<number, string>>(() =>
    Object.fromEntries(guess.columns.map((c) => [c.index, c.role])),
  )
  const [touched, setTouched] = useState<Set<number>>(new Set())
  const chosen = Object.values(roles).filter((r) => r !== 'ignore')
  const missing = REQUIRED.filter((r) => !chosen.includes(r))
  const duplicated = [...new Set(chosen.filter((r, i) => chosen.indexOf(r) !== i))]
  const problem =
    missing.length > 0
      ? `Choose the column for: ${missing.map((r) => ROLE_NAMES[r]).join(', ')}.`
      : duplicated.length > 0
        ? `Each meaning can be given to one column only: ${duplicated.map((r) => ROLE_NAMES[r]).join(', ')}.`
        : null
  const toCheck = guess.columns.filter((c) => c.needs_review && !touched.has(c.index)).length

  const columns: TableColumnsType<ColumnGuess> = [
    { title: 'Column', key: 'col', width: 80, render: (_, c) => columnLetter(c.index) },
    {
      title: 'Title in the file',
      key: 'label',
      render: (_, c) => c.label || <Typography.Text type="secondary">(no title)</Typography.Text>,
    },
    {
      title: 'First value',
      key: 'sample',
      ellipsis: true,
      // 12/16：返回的是元素，antd 不会自动加悬停全文 → 自己加
      render: (_, c) => (
        <Typography.Text type="secondary" title={String(sample[c.index] ?? '')}>
          {sample[c.index] ?? ''}
        </Typography.Text>
      ),
    },
    {
      title: 'Meaning',
      key: 'role',
      width: 260,
      render: (_, c) => (
        <Space>
          <Select
            aria-label={`Meaning of column ${columnLetter(c.index)}`}
            style={{ width: 170 }}
            value={roles[c.index]}
            options={Object.entries(ROLE_NAMES).map(([value, label]) => ({ value, label }))}
            onChange={(v) => {
              setRoles((r) => ({ ...r, [c.index]: v }))
              setTouched((t) => new Set(t).add(c.index))
            }}
          />
          {c.needs_review && !touched.has(c.index) && <Status tone="attention">Check</Status>}
          {c.source === 'llm' && (
            <Tooltip title={`Suggested by the AI from the column title (${Math.round(c.confidence * 100)}%)`}>
              <span style={{ fontSize: 12, color: C.muted, borderBottom: `1px dotted ${C.muted}` }}>AI</span>
            </Tooltip>
          )}
        </Space>
      ),
    },
  ]

  return (
    <Space orientation="vertical" size="small" style={{ width: '100%' }}>
      <Typography.Title level={5} style={{ margin: 0 }}>
        Confirm the columns
      </Typography.Title>
      <Typography.Text type="secondary">
        This sheet is not one of the known layouts. Check the header row and what each column means; orange
        columns need a look.
      </Typography.Text>
      <Space>
        <span>Header row</span>
        <InputNumber
          aria-label="Header row"
          min={1}
          value={guess.header_row ?? 1}
          onChange={(v) => v && v !== guess.header_row && onHeaderRowChange(v)}
        />
      </Space>
      {guess.warnings.length > 0 && (
        <Alert
          type="info"
          showIcon
          title={
            <ul style={{ margin: 0, paddingLeft: 16 }}>
              {guess.warnings.map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          }
        />
      )}
      <Table<ColumnGuess>
        size="small"
        rowKey="index"
        columns={columns}
        dataSource={guess.columns}
        pagination={false}
        rowClassName={(c) => (c.needs_review && !touched.has(c.index) ? 'row-attention' : '')}
        onRow={(c) => ({
          style: c.needs_review && !touched.has(c.index) ? { background: C.amberTint } : undefined,
        })}
      />
      <Space>
        <Tooltip title={!datapointName ? 'Choose a datapoint in the side bar first' : problem}>
          <Button
            type="primary"
            disabled={!datapointName || problem !== null}
            loading={importing}
            onClick={() =>
              onImport({
                header_row: guess.header_row ?? 1,
                columns: Object.fromEntries(Object.entries(roles).map(([k, v]) => [k, v])),
              })
            }
          >
            Import with these columns{datapointName ? ` into ${datapointName}` : ''}
          </Button>
        </Tooltip>
        {problem ? (
          <Typography.Text type="warning">{problem}</Typography.Text>
        ) : (
          toCheck > 0 && (
            <Typography.Text type="secondary">{toCheck} column(s) still marked Check.</Typography.Text>
          )
        )}
      </Space>
    </Space>
  )
}
