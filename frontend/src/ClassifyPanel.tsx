import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Progress, Space, Typography } from 'antd'
import {
  ApiError,
  getLatestRun,
  getRun,
  isActive,
  startClassification,
  type AgentRun,
} from './api'

// “Classify activities”按钮 + 进度（#7）：点按钮 → 后端建一条运行记录并在后台跑 →
// 这里每隔 pollMs 问一次进度，跑完通知上层重新读活动清单。
// 刷新页面时，如果上一次还在跑，接着显示进度。

interface Props {
  datapointId: number
  disabled?: boolean // 没有活动时不能跑
  onFinished: () => void // 跑完（成功或失败）后让上层刷新活动清单
  pollMs?: number // 测试里调小
}

export default function ClassifyPanel({ datapointId, disabled, onFinished, pollMs = 1000 }: Props) {
  const [run, setRun] = useState<AgentRun | null>(null)
  const [error, setError] = useState<string | null>(null)
  // 用 ref 记住最新的 onFinished：轮询的定时器不必因为它变了就重建
  const onFinishedRef = useRef(onFinished)
  useEffect(() => {
    onFinishedRef.current = onFinished
  }, [onFinished])

  // 打开页面：看看有没有上一次的运行（换 datapoint 时上层用 key 让这个组件重新挂载，状态自然清空）
  useEffect(() => {
    let active = true
    getLatestRun(datapointId)
      .then((r) => active && setRun(r))
      .catch(() => {}) // 读不到历史运行不影响使用
    return () => {
      active = false
    }
  }, [datapointId])

  // 运行中：定时问进度；结束后停下并通知上层
  const runId = run?.id
  const running = isActive(run)
  useEffect(() => {
    if (!running || runId === undefined) return
    const timer = setInterval(async () => {
      try {
        const r = await getRun(runId)
        setRun(r)
        if (!isActive(r)) onFinishedRef.current()
      } catch (e) {
        setError(e instanceof ApiError ? e.message : 'Lost contact with the backend.')
      }
    }, pollMs)
    return () => clearInterval(timer) // 组件卸载或运行结束时停止轮询
  }, [running, runId, pollMs])

  async function start() {
    setError(null)
    try {
      setRun(await startClassification(datapointId))
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not start the agent.')
    }
  }

  const percent = run && run.total > 0 ? Math.round((100 * run.processed) / run.total) : 0
  return (
    <Space orientation="vertical" style={{ width: '100%' }}>
      <Space wrap>
        <Button onClick={start} disabled={disabled || running} loading={running}>
          {run ? 'Classify again' : 'Classify activities'}
        </Button>
        <Typography.Text type="secondary">
          The agent assigns each activity a hotspot category; you can change any of them below.
        </Typography.Text>
      </Space>
      {running && run && (
        <div aria-label="Classification progress">
          <Progress percent={percent} size="small" status="active" />
          <Typography.Text type="secondary">
            {run.total > 0 ? `Classifying… ${run.processed} / ${run.total}` : 'Starting…'}
          </Typography.Text>
        </div>
      )}
      {run?.status === 'succeeded' && (
        <Alert
          type={run.error ? 'warning' : 'success'}
          showIcon
          title={`Classified with ${run.model} (${run.tokens} tokens).`}
          description={run.error ? `Some requests failed: ${run.error}` : undefined}
        />
      )}
      {run?.status === 'failed' && (
        <Alert type="error" showIcon title="The classification failed." description={run.error} />
      )}
      {error && <Alert type="error" showIcon title={error} />}
    </Space>
  )
}
