import { useState } from 'react'
import { Button, Empty, Input, Popover, Segmented, Space, Table, Typography, message } from 'antd'
import type { TableColumnsType } from 'antd'
import { ApiError, dismissDataCheck, type DataChecks, type DataIssue } from './api'
import Icon from './Icon'
import { C } from './theme'
import { CalmNote, Mono } from './ui'

// Inventory 页 Activities 卡片的第三个视图 “Data checks”（FR-16）：系统自动发现的数据问题。
// 每行：原文件行号、哪条活动、什么问题和原因；研究员（审核人也可以）看过后点 “Mark as OK” 写一句说明，
// 以后不再提示；点 “Reopen” 撤销。修数据（改单位、换因子）在原来的地方做，现算的检查会自己消失。
// 规则和后端接口见 backend/app/data_checks.py。

type Filter = 'open' | 'dismissed'

// “Mark as OK”：弹出一个小框写说明（必填）
function DismissButton({ issue, onSave }: { issue: DataIssue; onSave: (i: DataIssue, note: string) => Promise<boolean> }) {
  const [open, setOpen] = useState(false)
  const [note, setNote] = useState('')
  const [saving, setSaving] = useState(false)
  const save = async () => {
    setSaving(true)
    const ok = await onSave(issue, note.trim())
    setSaving(false)
    if (ok) {
      setOpen(false)
      setNote('')
    }
  }
  const content = (
    <Space orientation="vertical" style={{ width: 300 }}>
      <Typography.Text type="secondary">Say in a few words why this is not a problem.</Typography.Text>
      <Input.TextArea
        aria-label="Why this is OK"
        autoSize={{ minRows: 2, maxRows: 4 }}
        maxLength={500}
        value={note}
        onChange={(e) => setNote(e.target.value)}
        placeholder="e.g. Checked with the expert: the sign is correct"
      />
      <Space>
        <Button type="primary" size="small" disabled={!note.trim()} loading={saving} onClick={save}>
          Save
        </Button>
        <Button size="small" onClick={() => setOpen(false)}>
          Cancel
        </Button>
      </Space>
    </Space>
  )
  return (
    <Popover trigger="click" open={open} onOpenChange={setOpen} title="Mark as OK" content={content}>
      <Button size="small">Mark as OK</Button>
    </Popover>
  )
}

export default function DataChecksPanel({
  checks,
  onChanged,
}: {
  checks: DataChecks
  onChanged: (next: DataChecks) => void
}) {
  const [filter, setFilter] = useState<Filter>('open')
  const [toast, toastHolder] = message.useMessage()

  async function decide(i: DataIssue, dismissed: boolean, note?: string): Promise<boolean> {
    try {
      onChanged(await dismissDataCheck(i.activity_id, i.type, dismissed, note))
      toast.success(dismissed ? `Marked as OK: ${i.activity}` : `Reopened: ${i.activity}`, 2)
      return true
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : 'Could not save.', 4)
      return false
    }
  }

  const rows = checks.issues.filter((i) => i.dismissed === (filter === 'dismissed'))
  const columns: TableColumnsType<DataIssue> = [
    {
      title: 'Row',
      key: 'row',
      width: 70,
      render: (_, i) => (i.source_row ? <Mono muted>{i.source_row}</Mono> : null),
    },
    {
      title: 'Activity',
      key: 'activity',
      width: '28%',
      render: (_, i) => (
        <div>
          <div style={{ fontWeight: 500 }}>{i.activity}</div>
          <div style={{ color: C.muted, fontSize: 13 }}>{[i.stage, i.process !== i.stage ? i.process : null].filter(Boolean).join(' · ')}</div>
        </div>
      ),
    },
    {
      title: 'Problem',
      key: 'problem',
      render: (_, i) => (
        <div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 7, fontWeight: 600, color: i.dismissed ? C.soft : C.amber }}>
            <span style={{ width: 7, height: 7, borderRadius: 4, background: i.dismissed ? C.faint : C.amber, flex: 'none' }} />
            {i.title}
          </div>
          <div style={{ color: C.soft, fontSize: 13.5, marginTop: 2 }}>{i.message}</div>
        </div>
      ),
    },
    {
      title: '',
      key: 'action',
      width: 130,
      align: 'right',
      render: (_, i) =>
        i.dismissed ? (
          <Button size="small" type="link" onClick={() => decide(i, false)}>
            Reopen
          </Button>
        ) : (
          <DismissButton issue={i} onSave={(x, note) => decide(x, true, note)} />
        ),
    },
  ]

  return (
    <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
      {toastHolder}
      <CalmNote>
        Possible mistakes found automatically in the imported data, such as an input written with the wrong sign or an
        electricity amount in hours. Fix the data where it is wrong; if it is right, mark it as OK with a short note.
      </CalmNote>
      <Segmented<Filter>
        aria-label="Show checks"
        value={filter}
        onChange={setFilter}
        options={[
          { value: 'open', label: `Open · ${checks.open}` },
          { value: 'dismissed', label: `Marked as OK · ${checks.dismissed}` },
        ]}
      />
      {rows.length === 0 ? (
        <Empty
          style={{ margin: '24px 0' }}
          image={<span style={{ color: C.leaf }}><Icon name="check" size={32} /></span>}
          styles={{ image: { height: 40 } }}
          description={filter === 'open' ? 'No open problems in this data.' : 'Nothing marked as OK yet.'}
        />
      ) : (
        <Table<DataIssue>
          size="small"
          rowKey={(i) => `${i.activity_id}-${i.type}`}
          columns={columns}
          dataSource={rows}
          pagination={rows.length > 20 ? { pageSize: 20, showSizeChanger: false } : false}
        />
      )}
    </Space>
  )
}
