import { useEffect, useState } from 'react'
import { Alert, Button, Dropdown, Empty, Input, Modal, Progress, Space, Spin, Table, Tooltip, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { ApiError, deleteDatapoint, getDashboard, type DashboardRow } from './api'
import { formatNumber, impactScale, NEXT_STEP, SHORT_NAMES } from './format'
import Icon from './Icon'
import Status from './Status'
import { NUM } from './theme'
import { useUser } from './user'

// Dashboard（M7，FR-32）：每个 datapoint 一行——LCA 四步走到哪了、主要结果是多少。
// 数字都来自各页面同一套计算（后端 app/api/dashboard.py），点 Open 跳到下一步要做的页面。

interface Props {
  onOpen: (row: DashboardRow, step: number) => void
  // 变了就重新读：在侧栏新建 / 切换 datapoint、保存或导入之后（10/26 修：以前新建后这页不更新）
  refreshKey?: string | number
  // 12/15：删了一份研究之后通知 App（侧栏重新读列表；删的是当前研究时换到别的）
  onDeleted?: () => void
}

// 行末 “⋯”：平时透明（仍占位置，行不会跳动），悬停这一行 / 键盘焦点 / 菜单打开时显示；触屏没有悬停 → 一直显示
const ROW_MENU_CSS = `
.study-row .row-more { opacity: 0; transition: opacity .12s; }
.study-row:hover .row-more, .study-row .row-more:focus-visible, .study-row .row-more.ant-dropdown-open { opacity: 1; }
@media (hover: none) { .study-row .row-more { opacity: 1; } }
`

export default function DashboardPage({ onOpen, refreshKey = 0, onDeleted }: Props) {
  const [rows, setRows] = useState<DashboardRow[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const isAdmin = useUser().user.role === 'admin'
  // 12/15 删除研究：要输入研究名称确认（像 GitHub 删仓库），只有管理员能删
  const [deleting, setDeleting] = useState<DashboardRow | null>(null)
  const [typed, setTyped] = useState('')
  const [deleteError, setDeleteError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function confirmDelete() {
    if (!deleting) return
    setBusy(true)
    try {
      await deleteDatapoint(deleting.datapoint_id, typed.trim())
      setRows((rs) => rs?.filter((r) => r.datapoint_id !== deleting.datapoint_id) ?? rs)
      setDeleting(null)
      onDeleted?.()
    } catch (e) {
      setDeleteError(e instanceof ApiError ? e.message : 'Could not delete the study.')
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    let active = true
    getDashboard()
      .then((r) => {
        if (!active) return
        setRows(r)
        setError(null)
      })
      .catch((e) => active && setError(e instanceof ApiError ? e.message : 'Could not load the dashboard.'))
    return () => {
      active = false
    }
  }, [refreshKey])

  if (error) return <Alert style={{ marginTop: 24 }} type="error" showIcon title={error} />
  if (rows === null) return <Spin style={{ marginTop: 48, display: 'block' }} description="Loading…" />
  if (rows.length === 0)
    return (
      <Empty
        style={{ marginTop: 48 }}
        description="No datapoints yet. Create a project and a datapoint in the side bar (open the study card at the top)."
      />
    )

  const columns: TableColumnsType<DashboardRow> = [
    {
      title: 'Datapoint',
      key: 'name',
      // 10/30：各列按比例分宽度（加起来 100%），多出来的空间平均分到每一列，列与列之间的间距才均匀
      width: '15%',
      render: (_, r) => (
        <Space orientation="vertical" size={0} style={{ width: '100%' }}>
          <Typography.Text strong ellipsis={{ tooltip: r.datapoint_name }}>{r.datapoint_name}</Typography.Text>
          <Typography.Text type="secondary" ellipsis={{ tooltip: r.project_name }}>{r.project_name}</Typography.Text>
        </Space>
      ),
    },
    {
      title: 'Goal & scope',
      key: 'goal',
      width: '13%',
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
      width: '13%',
      render: (_, r) =>
        r.activities ? (
          // 12/21 用户：“26 activities · 1 file” 折成两行不好看 → 固定两行：上面活动数，下面小字文件数（和 Datapoint 列一样）
          <Space orientation="vertical" size={0}>
            <span style={{ whiteSpace: 'nowrap' }}>{r.activities} activities</span>
            <Typography.Text type="secondary" style={{ fontSize: 12.5, whiteSpace: 'nowrap' }}>
              {r.files} {r.files === 1 ? 'file' : 'files'}
            </Typography.Text>
          </Space>
        ) : (
          <Typography.Text type="secondary">No activities</Typography.Text>
        ),
    },
    {
      title: 'Factors reviewed',
      key: 'review',
      width: '18%',
      render: (_, r) => {
        if (!r.activities) return <Typography.Text type="secondary">—</Typography.Text>
        const share = Math.round((r.reviewed / r.activities) * 100)
        const notMatched = r.activities - r.matched
        return (
          <Space orientation="vertical" size={0} style={{ width: '100%' }}>
            <Progress percent={share} size="small" aria-label={`${r.datapoint_name} reviewed`} />
            {/* 12/21 用户：一句话折两行不好看 → 第一行已审核数，其余（待审 / 没匹配）放第二行，每行不断开 */}
            <Typography.Text type="secondary" style={{ fontSize: 12, whiteSpace: 'nowrap' }}>
              {r.reviewed} of {r.activities} reviewed
            </Typography.Text>
            {(r.to_review > 0 || notMatched > 0) && (
              <Typography.Text type="secondary" style={{ fontSize: 12, whiteSpace: 'nowrap' }}>
                {[r.to_review ? `${r.to_review} to review` : '', notMatched ? `${notMatched} not matched` : '']
                  .filter(Boolean)
                  .join(' · ')}
              </Typography.Text>
            )}
          </Space>
        )
      },
    },
    {
      title: 'Result per functional unit',
      key: 'result',
      width: '22%',
      // 10/30 修：以前不设宽度，窗口不全屏时被挤成一词一行；数字太大时和结果页一样换成 t（512,400 kg → 512.4 t）
      render: (_, r) => {
        const h = r.headline
        if (!h) return <Typography.Text type="secondary">—</Typography.Text>
        const counted = `${SHORT_NAMES[h.code] ?? h.name} · ${h.counted} of ${h.flows} flows counted`
        // 一条都没算进去时不显示 0（不是“排放为 0”，而是还没有结果）
        if (h.counted === 0)
          return (
            <Space orientation="vertical" size={0}>
              <Typography.Text type="secondary">Not counted yet</Typography.Text>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {counted}
              </Typography.Text>
            </Space>
          )
        const scale = impactScale(h.unit, h.per_fu)
        return (
          <Space orientation="vertical" size={0} style={{ width: '100%' }}>
            <Typography.Text
              ellipsis={{
                tooltip: `${formatNumber(h.per_fu * scale.factor)} ${scale.unit}${h.reference_unit ? ` / ${h.reference_unit}` : ''}`,
              }}
              style={{ whiteSpace: 'nowrap' }}
            >
              <Typography.Text strong style={NUM}>
                {formatNumber(h.per_fu * scale.factor)}
              </Typography.Text>{' '}
              {scale.unit}
              {h.reference_unit ? ` / ${h.reference_unit}` : ''}
            </Typography.Text>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {counted}
            </Typography.Text>
          </Space>
        )
      },
    },
    {
      title: 'Next',
      key: 'next',
      // 12/16 修：按钮 + “⋯” 要 ~190 px；按比例算时窗口窄就挤出表格（用户截图）→ 固定像素宽，其他列按比例分剩下的
      width: 210, // 10/28 修：以前不设宽度，被挤成一词一行；10/30 按钮文字改短（format.ts NEXT_STEP）
      // 10/30：下一步本身就是按钮（原来是“文字 + Open”两样，窄窗口放不下）
      render: (_, r) => {
        const next = NEXT_STEP[r.next_step]
        return (
          // 12/16 用户（选 ①）：删除收进 “⋯” 菜单，和 Next 按钮同样的描边小方块；平时看不见，
          // 鼠标移到这一行、键盘切到它、菜单打开时才显示（ROW_MENU_CSS）
          <Space size={6} style={{ flexWrap: 'nowrap' }}>
            <Button size="small" onClick={() => onOpen(r, next.step)} aria-label={`Open ${r.datapoint_name}`}>
              {next.text} →
            </Button>
            {isAdmin && (
              <Dropdown
                trigger={['click']}
                placement="bottomRight"
                menu={{
                  items: [{ key: 'delete', danger: true, label: 'Delete study…' }],
                  onClick: () => {
                    setTyped('')
                    setDeleteError(null)
                    setDeleting(r)
                  },
                }}
              >
                <Button
                  size="small"
                  className="row-more"
                  aria-label={`More actions for ${r.datapoint_name}`}
                  icon={<Icon name="more" size={16} />}
                />
              </Dropdown>
            )}
          </Space>
        )
      },
    },
  ]

  return (
    <Space orientation="vertical" size={12} style={{ width: '100%' }}>
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        Results show GWP100 per functional unit (or the first impact category when GWP100 is not chosen), the same
        figure as on the results page.
      </Typography.Text>
      {/* 固定列宽，窗口放不下时左右滚动，不再把某一列挤窄（10/30） */}
      <style>{ROW_MENU_CSS}</style>
      <Table<DashboardRow>
        rowClassName="study-row"
        rowKey="datapoint_id"
        columns={columns}
        dataSource={rows}
        pagination={false}
        tableLayout="fixed"
        scroll={{ x: 940 }} // 12/16：Next 列固定 210 px 后最小宽度 +60 // 10/30：1120 → 880，笔记本宽度下不用左右滚、按钮不被切（单元格边距保持默认，不挤）
      />
      <Modal
        open={deleting !== null}
        title={`Delete ${deleting?.datapoint_name ?? ''}?`}
        okText="Delete study"
        okButtonProps={{ danger: true, disabled: typed.trim() !== deleting?.datapoint_name, loading: busy }}
        onOk={confirmDelete}
        onCancel={() => setDeleting(null)}
        destroyOnHidden
      >
        <Space orientation="vertical" size={10} style={{ width: '100%' }}>
          <Typography.Text>
            This deletes the study with all its activities, factor reviews and results. It cannot be undone; the
            deletion is kept in the audit log.
          </Typography.Text>
          <Typography.Text>
            Type <Typography.Text strong>{deleting?.datapoint_name}</Typography.Text> to confirm.
          </Typography.Text>
          <Input aria-label="Study name" value={typed} onChange={(e) => setTyped(e.target.value)} autoFocus />
          {deleteError && <Alert type="error" showIcon title={deleteError} />}
        </Space>
      </Modal>
    </Space>
  )
}
