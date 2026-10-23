import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Progress, Space, Tooltip, Typography } from 'antd'
import {
  ApiError,
  getLatestRun,
  getRun,
  isActive,
  startRun,
  type AgentRun,
  type RunKind,
  type RunScope,
} from './api'
import type { IconName } from './Icon'
import { C } from './theme'
import { Card, IconBox } from './ui'

// 运行 Agent 的按钮 + 进度：分类（#7）和因子匹配（#8）共用。点按钮 → 后端建一条运行记录并在后台跑 →
// 这里每隔 pollMs 问一次进度，跑完通知上层重新读活动清单。
// 刷新页面时，如果上一次还在跑，接着显示进度。

// 两种运行各自的文字
// missing(n)：“只补缺的”按钮上的文字
const MISSING: Record<RunKind, (n: number) => string> = {
  classify: (n) => `Classify ${n} unclassified`,
  match: (n) => `Match ${n} without suggestions`,
}

const TEXT: Record<RunKind, Record<string, string>> = {
  classify: {
    start: 'Classify activities',
    again: 'Classify again',
    hint: 'The agent assigns each activity a hotspot category; you can change any of them in the table.',
    progress: 'Classifying…',
    done: 'Classified with',
    failed: 'The classification failed.',
  },
  match: {
    start: 'Match emission factors',
    again: 'Match again',
    hint: 'The agent suggests up to three emission factors per activity, with its reasons. Reviewed activities are kept.',
    progress: 'Matching…',
    done: 'Matched with',
    failed: 'The factor matching failed.',
  },
}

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
  const [run, setRun] = useState<AgentRun | null>(null)
  const [error, setError] = useState<string | null>(null)
  // 用 ref 记住最新的 onFinished：轮询的定时器不必因为它变了就重建
  const onFinishedRef = useRef(onFinished)
  useEffect(() => {
    onFinishedRef.current = onFinished
  }, [onFinished])
  // 已经通知过的运行：两次轮询可能同时看到“结束”，每次运行只通知上层一次
  const notifiedRef = useRef<number | null>(null)

  // 打开页面：看看有没有上一次的运行（换 datapoint 时上层用 key 让这个组件重新挂载，状态自然清空）
  useEffect(() => {
    let active = true
    getLatestRun(datapointId, kind)
      .then((r) => active && setRun(r))
      .catch(() => {}) // 读不到历史运行不影响使用
    return () => {
      active = false
    }
  }, [datapointId, kind])

  // 运行中：定时问进度；结束后停下并通知上层
  const runId = run?.id
  const running = isActive(run)
  useEffect(() => {
    if (!running || runId === undefined) return
    const timer = setInterval(async () => {
      try {
        const r = await getRun(runId)
        setRun(r)
        if (!isActive(r) && notifiedRef.current !== r.id) {
          notifiedRef.current = r.id
          onFinishedRef.current()
        }
      } catch (e) {
        setError(e instanceof ApiError ? e.message : 'Lost contact with the backend.')
      }
    }, pollMs)
    return () => clearInterval(timer) // 组件卸载或运行结束时停止轮询
  }, [running, runId, pollMs])

  async function start(scope: RunScope = 'all') {
    setError(null)
    try {
      setRun(await startRun(datapointId, kind, scope))
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not start the agent.')
    }
  }

  const percent = run && run.total > 0 ? Math.round((100 * run.processed) / run.total) : 0
  const lastRun =
    run?.status === 'succeeded' ? `${text.done} ${run.model} (${run.tokens} tokens).` + (run.error ? ` Some requests failed: ${run.error}` : '') : null
  if (card) {
    return (
      <Card padding="18px 22px" ariaLabel={card.title}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 16 }}>
          <IconBox name={card.icon} />
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ fontWeight: 600 }}>{card.title}</div>
            {running && run ? (
              <div aria-label={`${text.start} progress`} style={{ color: C.muted, fontSize: 13.5 }}>
                {run.total > 0 ? `${text.progress} ${run.processed} / ${run.total}` : 'Starting…'}
              </div>
            ) : (
              <Tooltip title={lastRun ?? text.hint}>
                <div style={{ color: run?.error && run.status === 'succeeded' ? C.amber : C.muted, fontSize: 13.5 }}>
                  {card.status}
                </div>
              </Tooltip>
            )}
            {run?.status === 'failed' && (
              <Tooltip title={run.error}>
                <div style={{ color: C.red, fontSize: 13 }}>{text.failed}</div>
              </Tooltip>
            )}
            {error && <div style={{ color: C.red, fontSize: 13 }}>{error}</div>}
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', justifyContent: 'flex-end' }}>
            {run && missing > 0 && !running && (
              <Button type="primary" onClick={() => start('missing')} disabled={disabled}>
                {MISSING[kind](missing)}
              </Button>
            )}
            <Button
              type={run ? 'default' : 'primary'}
              aria-label={run ? text.again : text.start}
              onClick={() => start('all')}
              disabled={disabled || running}
              loading={running}
            >
              {run ? 'Run again' : text.start}
            </Button>
          </div>
        </div>
        {running && run && run.total > 0 && (
          <div style={{ marginTop: 10 }}>
            <Progress percent={percent} size="small" status="active" showInfo={false} />
          </div>
        )}
      </Card>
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
