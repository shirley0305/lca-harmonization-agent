import { Alert, Button, Dropdown, Progress, Space, Tooltip, Typography } from 'antd'
import type { RunKind, RunScope } from './api'
import { MISSING, TEXT, useAgentRun, type AgentRunState } from './agentRun'
import Icon, { type IconName } from './Icon'
import { C } from './theme'
import { EditorOnly, StepCard } from './ui'

// 运行 Agent 的按钮 + 进度：分类（#7）和因子匹配（#8）共用。点按钮 → 后端建一条运行记录并在后台跑 →
// 这里每隔 pollMs 问一次进度，跑完通知上层重新读活动清单。
// 刷新页面时，如果上一次还在跑，接着显示进度。


interface Props {
  kind: RunKind
  datapointId: number
  disabled?: boolean // 没有活动时不能跑
  onFinished: () => void // 跑完（成功或失败）后让上层刷新活动清单
  missing?: number // 还没有结果的活动数（没分类的 / 没有建议的）：大于 0 时多一个“只补这些”的按钮
  pollMs?: number // 测试里调小
  // Inventory 页顶部的小卡片（10/23 效果图）：图标 + 名字 + 状态，右边按钮
  card?: { title: string; icon: IconName; status: string }
}

// 12/16 用户（方案 C）：活动表 Category 列标题上的 Classify 按钮 + 菜单 + 短状态。无状态：状态来自 useAgentRun，
// 选了菜单项交给上层 onPick（上层先弹确认框再 start）
export function RunMenu({
  kind,
  state,
  missing,
  disabled,
  status,
  onPick,
}: {
  kind: RunKind
  state: AgentRunState
  missing: number
  disabled?: boolean
  status: string
  onPick: (scope: RunScope) => void
}) {
  const text = TEXT[kind]
  const { run, running, error } = state
  const items = [
    ...(run && missing > 0 ? [{ key: 'missing', label: MISSING[kind](missing) }] : []),
    { key: 'all', label: run ? text.again : text.start },
  ]
  const failed = run?.status === 'failed' ? text.failed : error
  // 还没分过、或有没分类的活动：图标用琥珀色，提醒这里要点
  const needed = !running && (run === null || missing > 0)
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontWeight: 400 }}>
      <EditorOnly>
        <Dropdown
          trigger={['click']}
          disabled={disabled || running}
          menu={{ items, onClick: ({ key }) => onPick(key === 'missing' ? 'missing' : 'all') }}
        >
          <Tooltip title={failed ?? (running ? undefined : run ? text.again : text.start)}> {/* 12/16 用户：提示只说是什么，不写长说明 */}
            {/* 12/16 用户：平时只要没有框的小 ✦ 图标；还没分类（或有没分类的）时才写出 “Classify”，告诉用户这里能点 */}
            <Button
              size="small"
              type={needed ? 'link' : 'text'}
              aria-label={text.start}
              loading={running}
              icon={<Icon name={kind === 'match' ? 'target' : 'sparkle'} size={needed ? 14 : 15} />}
              style={{ color: failed ? C.red : needed ? C.amber : C.leaf, ...(needed ? { paddingInline: 4, fontWeight: 500 } : {}) }}
            >
              {needed ? (kind === 'match' ? 'Match' : 'Classify') : null}
            </Button>
          </Tooltip>
        </Dropdown>
      </EditorOnly>
      <span aria-label={running ? `${text.start} progress` : undefined} style={{ color: missing > 0 && !running ? C.amber : C.muted, fontSize: 12.5 }}>
        {running && run ? (run.total > 0 ? `${run.processed} / ${run.total}` : '…') : status}
      </span>
    </span>
  )
}

export default function AgentRunPanel({
  kind,
  datapointId,
  disabled,
  onFinished,
  missing = 0,
  pollMs = 1000,
  card,
}: Props) {
  const text = TEXT[kind]
  const { run, error, running, start, percent, lastRun } = useAgentRun(kind, datapointId, onFinished, pollMs)

  if (card) {
    return (
      <StepCard
        icon={card.icon}
        title={card.title}
        status={
          running && run ? (
            <span aria-label={`${text.start} progress`}>
              {run.total > 0 ? `${text.progress} ${run.processed} / ${run.total}` : 'Starting…'}
            </span>
          ) : (
            <Tooltip title={lastRun ?? text.hint}>
              <span style={{ color: run?.error && run.status === 'succeeded' ? C.amber : undefined }}>{card.status}</span>
            </Tooltip>
          )
        }
        actions={
          <>
            {run && missing > 0 && !running && (
              <EditorOnly>
                <Button type="primary" onClick={() => start('missing')} disabled={disabled}>
                  {MISSING[kind](missing)}
                </Button>
              </EditorOnly>
            )}
            <EditorOnly>
              <Button
                type={run ? 'default' : 'primary'}
                aria-label={run ? text.again : text.start}
                onClick={() => start('all')}
                disabled={disabled || running}
                loading={running}
              >
                {/* 卡片标题已经写了做什么，按钮只写 Run（10/26 修：长按钮把左边文字挤成一列） */}
                {run ? 'Run again' : 'Run'}
              </Button>
            </EditorOnly>
          </>
        }
        footer={
          <>
            {run?.status === 'failed' && (
              <Tooltip title={run.error}>
                <div style={{ color: C.red, fontSize: 13, marginTop: 8 }}>{text.failed}</div>
              </Tooltip>
            )}
            {error && <div style={{ color: C.red, fontSize: 13, marginTop: 8 }}>{error}</div>}
            {running && run && run.total > 0 && (
              <div style={{ marginTop: 10 }}>
                <Progress percent={percent} size="small" status="active" showInfo={false} />
              </div>
            )}
          </>
        }
      />
    )
  }
  // 紧凑版（10/22 页面优化）：放进 Inventory 页顶部流水线的一栏里——按钮在上，上次运行的情况一行小字在下；
  // 只有失败才用醒目的红框
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <Space wrap size="small">
        {/* 只补缺的：已经跑过、但还有没结果的活动时才出现；已有结果的不动，省 token */}
        {run && missing > 0 && !running && (
          <Button size="small" type="primary" onClick={() => start('missing')} disabled={disabled}>
            {MISSING[kind](missing)}
          </Button>
        )}
        <Tooltip title={run ? 'Runs the agent on every activity again (reviewed ones are kept).' : text.hint}>
          <Button
            size="small"
            type={run ? 'default' : 'primary'}
            onClick={() => start('all')}
            disabled={disabled || running}
            loading={running}
          >
            {run ? text.again : text.start}
          </Button>
        </Tooltip>
      </Space>
      {running && run && (
        <div aria-label={`${text.start} progress`}>
          <Progress percent={percent} size="small" status="active" />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {run.total > 0 ? `${text.progress} ${run.processed} / ${run.total}` : 'Starting…'}
          </Typography.Text>
        </div>
      )}
      {run?.status === 'succeeded' && (
        <Typography.Text type={run.error ? 'warning' : 'secondary'} style={{ fontSize: 12 }}>
          {`${text.done} ${run.model} (${run.tokens} tokens).`}
          {run.error && <span style={{ display: 'block' }}>Some requests failed: {run.error}</span>}
        </Typography.Text>
      )}
      {run?.status === 'failed' && (
        <Alert type="error" showIcon title={text.failed} description={run.error} />
      )}
      {error && <Alert type="error" showIcon title={error} />}
    </div>
  )
}
