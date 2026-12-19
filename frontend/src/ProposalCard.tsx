import { useEffect, useState } from 'react'
import { Button, Typography } from 'antd'
import { ApiError, confirmAskAction, undoAskAction, type AskActionSkipped, type AskProposal } from './api'
import { C } from './theme'
import { Mono } from './ui'

// 12/18 问答 Agent 提议的动作（human-in-the-loop）：照用户确认的效果图——
// 先列出要接受的行（活动 / 因子 / 置信度），研究员核对后点 Confirm 才执行；Cancel 什么都不改；
// 执行后可以在 30 分钟内 Undo。Agent 自己没有任何会改数据的工具（后端 app/agent/actions.py）。

const FIRST_ROWS = 3 // 先列几行，其余 “+ N more” 展开

type State =
  | { kind: 'waiting' }
  | { kind: 'working' }
  | { kind: 'done'; accepted: number; skipped: AskActionSkipped[]; undoToken: string | null }
  | { kind: 'undone'; reopened: number }
  | { kind: 'cancelled' }
  | { kind: 'failed'; message: string }

function minutesLeft(expiresAt: string, now: number): number {
  return Math.max(0, Math.ceil((Date.parse(expiresAt) - now) / 60000))
}

function skippedText(skipped: AskActionSkipped[]): string {
  const reasons = [...new Set(skipped.map((s) => s.reason))]
  return `skipped ${skipped.length} (${reasons.join('; ')})`
}

export default function ProposalCard({
  datapointId,
  proposal,
  onChanged,
}: {
  datapointId: number
  proposal: AskProposal
  onChanged?: () => void // 12/19 改了数据后通知外面（审核页重新读、侧栏数字更新）
}) {
  const [state, setState] = useState<State>({ kind: 'waiting' })
  const [all, setAll] = useState(false)
  // 现在的时间放进 state、每 20 秒更新：倒计时会走，过期后自动换成“请重新问”
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 20000)
    return () => clearInterval(id)
  }, [])
  const left = minutesLeft(proposal.expires_at, now)
  const message = (e: unknown) => (e instanceof ApiError ? e.message : 'Could not reach the server.')

  async function confirm() {
    setState({ kind: 'working' })
    try {
      const r = await confirmAskAction(datapointId, proposal.token)
      setState({ kind: 'done', accepted: r.accepted.length, skipped: r.skipped, undoToken: r.undo_token })
      if (r.accepted.length > 0) onChanged?.()
    } catch (e) {
      setState({ kind: 'failed', message: message(e) })
    }
  }

  async function undo(token: string) {
    setState({ kind: 'working' })
    try {
      const r = await undoAskAction(datapointId, token)
      setState({ kind: 'undone', reopened: r.reopened.length })
      if (r.reopened.length > 0) onChanged?.()
    } catch (e) {
      setState({ kind: 'failed', message: message(e) })
    }
  }

  const box = { border: `1px solid ${C.line}`, borderRadius: 10, marginTop: 12, fontSize: 13 }

  if (state.kind === 'cancelled') {
    return <div style={{ ...box, padding: '9px 13px', color: C.muted }}>Proposal cancelled. Nothing was changed.</div>
  }
  if (state.kind === 'undone') {
    return (
      <div role="status" style={{ ...box, padding: '9px 13px', color: C.soft }}>
        Undone: {state.reopened} {state.reopened === 1 ? 'activity is' : 'activities are'} waiting for review again.
      </div>
    )
  }
  if (state.kind === 'done') {
    return (
      <div>
        <div role="status" style={{ ...box, padding: '9px 13px', display: 'flex', alignItems: 'center', gap: 10 }}>
          <span aria-hidden style={{ color: C.leaf, fontWeight: 600 }}>✓</span>
          <span style={{ flex: 1 }}>
            Accepted {state.accepted}
            {state.skipped.length > 0 && <span style={{ color: C.muted }}> · {skippedText(state.skipped)}</span>}
          </span>
          {state.undoToken && (
            <Button size="small" onClick={() => undo(state.undoToken!)}>
              Undo
            </Button>
          )}
        </div>
        <div style={{ fontSize: 12, color: C.muted, marginTop: 6, lineHeight: 1.6 }}>
          Recorded in the audit log as accepted via Ask, by you. Match &amp; review is updated.
        </div>
      </div>
    )
  }

  const rows = all ? proposal.rows : proposal.rows.slice(0, FIRST_ROWS)
  const more = proposal.rows.length - rows.length
  const expired = left === 0
  return (
    <div role="group" aria-label="Proposed action" style={{ ...box, overflow: 'hidden' }}>
      <div
        style={{
          background: C.canvas,
          padding: '8px 13px',
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'baseline',
          borderBottom: `1px solid ${C.lineSoft}`,
        }}
      >
        <span style={{ fontWeight: 500, color: C.ink }}>
          Proposed: accept {proposal.count} suggestion{proposal.count === 1 ? '' : 's'}
        </span>
        <span style={{ fontSize: 12, color: expired ? C.amber : C.muted }}>
          {expired ? 'expired' : `expires in ${left} min`}
        </span>
      </div>
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'minmax(0, 1.1fr) minmax(0, 1fr) 44px',
          columnGap: 10,
          padding: '6px 13px',
          fontSize: 12.5,
        }}
      >
        <span style={{ color: C.muted }}>Activity</span>
        <span style={{ color: C.muted }}>Factor</span>
        <span style={{ color: C.muted, textAlign: 'right' }}>Conf.</span>
        {rows.map((r) => (
          <div key={r.mapping_id} style={{ display: 'contents' }}>
            <Typography.Text style={{ fontSize: 12.5, padding: '5px 0', borderTop: `1px solid ${C.lineSoft}` }} ellipsis={{ tooltip: r.activity }}>
              {r.activity}
            </Typography.Text>
            <Typography.Text
              style={{ fontSize: 12.5, padding: '5px 0', borderTop: `1px solid ${C.lineSoft}`, color: C.soft }}
              ellipsis={{ tooltip: `${r.factor} (${r.unit})` }}
            >
              {r.factor}
            </Typography.Text>
            <Mono muted style={{ fontSize: 12.5, textAlign: 'right', padding: '5px 0', borderTop: `1px solid ${C.lineSoft}` }}>
              {r.confidence == null ? '–' : r.confidence.toFixed(2)}
            </Mono>
          </div>
        ))}
      </div>
      {(more > 0 || all) && proposal.rows.length > FIRST_ROWS && (
        <Button type="link" size="small" style={{ padding: '0 13px 6px', height: 'auto', fontSize: 12.5 }} onClick={() => setAll((v) => !v)}>
          {all ? 'Show fewer' : `+ ${more} more`}
        </Button>
      )}
      {state.kind === 'failed' && (
        <div role="alert" style={{ padding: '0 13px 6px', color: C.red, fontSize: 12.5 }}>
          {state.message}
        </div>
      )}
      <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, padding: '8px 13px', borderTop: `1px solid ${C.lineSoft}` }}>
        {expired ? (
          <span style={{ color: C.muted, fontSize: 12.5 }}>Ask again to get a new proposal.</span>
        ) : (
          <>
            <Button size="small" disabled={state.kind === 'working'} onClick={() => setState({ kind: 'cancelled' })}>
              Cancel
            </Button>
            <Button size="small" type="primary" loading={state.kind === 'working'} onClick={confirm}>
              Confirm {proposal.count}
            </Button>
          </>
        )}
      </div>
    </div>
  )
}
