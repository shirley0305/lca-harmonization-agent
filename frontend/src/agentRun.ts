import { useEffect, useRef, useState } from 'react'
import { ApiError, getLatestRun, getRun, isActive, startRun, type AgentRun, type RunKind, type RunScope } from './api'

// 运行 Agent（分类 #7、因子匹配 #8）的状态和文字。12/16 从 AgentRunPanel.tsx 拆出来：Inventory 页把分类按钮放进
// 活动表列标题（antd 会把列标题渲染两次），状态要在页面里只留一份；组件文件只导出组件（fast refresh）

// 两种运行各自的文字
// missing(n)：“只补缺的”按钮上的文字
export const MISSING: Record<RunKind, (n: number) => string> = {
  classify: (n) => `Classify ${n} unclassified`,
  match: (n) => `Match ${n} without suggestions`,
}

export const TEXT: Record<RunKind, Record<string, string>> = {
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

// 12/16：运行状态（读上次运行、轮询进度、开始运行）抽成 hook——活动表的列标题会被 antd 渲染两次
// （表头 + 隐藏的量宽行），有状态的组件放进去就成了两份；这样上层只保留一份状态，列标题里放无状态的 RunMenu
export function useAgentRun(kind: RunKind, datapointId: number | null, onFinished: () => void, pollMs = 1000) {
  const text = TEXT[kind]
  // 按研究存：换研究时旧研究的运行自然不显示（不用在 effect 里清空）
  const [state, setState] = useState<{ dp: number | null; run: AgentRun | null; error: string | null }>({
    dp: datapointId,
    run: null,
    error: null,
  })
  const run = state.dp === datapointId ? state.run : null
  const error = state.dp === datapointId ? state.error : null
  const setRun = (r: AgentRun | null) => setState((s) => ({ dp: datapointId, run: r, error: s.dp === datapointId ? s.error : null }))
  const setError = (e: string | null) => setState((s) => ({ dp: datapointId, run: s.dp === datapointId ? s.run : null, error: e }))
  // 用 ref 记住最新的 onFinished：轮询的定时器不必因为它变了就重建
  const onFinishedRef = useRef(onFinished)
  useEffect(() => {
    onFinishedRef.current = onFinished
  }, [onFinished])
  // 已经通知过的运行：两次轮询可能同时看到“结束”，每次运行只通知上层一次
  const notifiedRef = useRef<number | null>(null)

  // 打开页面 / 换研究：看看有没有上一次的运行
  useEffect(() => {
    if (datapointId === null) return
    let active = true
    getLatestRun(datapointId, kind)
      .then((r) => active && setState({ dp: datapointId, run: r, error: null }))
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
        setState((s) => ({ ...s, run: r }))
        if (!isActive(r) && notifiedRef.current !== r.id) {
          notifiedRef.current = r.id
          onFinishedRef.current()
        }
      } catch (e) {
        setState((s) => ({ ...s, error: e instanceof ApiError ? e.message : 'Lost contact with the backend.' }))
      }
    }, pollMs)
    return () => clearInterval(timer) // 组件卸载或运行结束时停止轮询
  }, [running, runId, pollMs])

  async function start(scope: RunScope = 'all') {
    if (datapointId === null) return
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
  return { run, error, running, start, percent, lastRun }
}
export type AgentRunState = ReturnType<typeof useAgentRun>


// 确认框的文字（12/16 用户：点了要再确认一次；重新分类会覆盖手改过的类别，要说清楚）
export function runConfirmText(kind: RunKind, scope: RunScope, again: boolean, total: number, missing: number) {
  if (kind === 'match') {
    if (scope === 'missing')
      return {
        title: `Match the ${missing} ${missing === 1 ? 'activity' : 'activities'} without suggestions?`,
        content: 'Only activities without a suggested factor are sent to the agent; the others stay as they are.',
        okText: 'Match these',
      }
    return again
      ? {
          title: `Match all ${total} activities again?`,
          content: "The agent's earlier suggestions are replaced. Activities you have already reviewed are kept.",
          okText: 'Match again',
        }
      : {
          title: `Match factors for ${total} activities?`,
          content: 'The agent suggests up to three emission factors per activity, with its reasons. Nothing counts until you accept a factor.',
          okText: 'Match',
        }
  }
  if (scope === 'missing')
    return {
      title: `Classify the ${missing} unclassified ${missing === 1 ? 'activity' : 'activities'}?`,
      content: 'Only activities without a category are sent to the agent; the others stay as they are.',
      okText: 'Classify these',
    }
  return again
    ? {
        title: `Classify all ${total} activities again?`,
        content: 'The agent assigns a hotspot category to every activity again. Categories you changed by hand are replaced.',
        okText: 'Classify again',
      }
    : {
        title: `Classify ${total} activities?`,
        content: 'The agent assigns each activity a hotspot category. You can change any of them in the table afterwards.',
        okText: 'Classify',
      }
}

