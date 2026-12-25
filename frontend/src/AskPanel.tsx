import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Input, Popconfirm, Spin, Tooltip, Typography } from 'antd'
import {
  ApiError,
  askQuestionStream,
  deleteAskConversation,
  getAskConversation,
  listAskConversations,
  rateAnswer,
  type AskAnswer,
  type AskConversation,
  type AskChart,
  type AskTurn,
  type Datapoint,
  type FeedbackReason,
} from './api'
import Icon from './Icon'
import type { Page } from './pages'
import { whenText } from './format'
import { C } from './theme'
import ProposalCard from './ProposalCard'
import { Bar, Mono } from './ui'

// 研究问答（C1，FR-22；11/3 照用户确认的效果图）：侧栏 Ask → 右侧面板，任何一页都能问当前研究。
// 一问一答排成对话；每条回答下面是小条形图（有可画的数时）、它依据的活动（“Based on”）和可展开的 “How this was found”
// （Agent 查了哪些工具）——研究员能检查它的思路。示例问题跟着页面变。
// 后端见 backend/app/agent/ask.py（planner + tools，数字只来自工具）。
// 12/11：流式（SSE）——等回答时显示 Agent 正在查什么，回答一段段出现；可以追问。
// 12/14：带最近 10 轮问答（后端再按字数截），用户一直在一个对话里问也行；“Start over” 只是可选的清空。
// 12/25：对话存在服务器（照用户确认的效果图）——打开面板接着上次的对话；History 里翻以前的、删掉不要的；
// New chat 开新对话（取代 Start over）。长对话最早几轮由后端压缩成摘要，顶上一行灰字说明。

// 页面 → 后端认的 page 代码
const PAGE_CODE: Partial<Record<Page, string>> = {
  overview: 'overview',
  goal: 'goal_scope',
  inventory: 'inventory',
  review: 'review',
  results: 'results',
}

const SUGGESTIONS: Partial<Record<Page, string[]>> = {
  inventory: ['Which data problems are open?', 'Which activities are not classified?', 'Where does the electricity quantity come from?'],
  // 12/18：最后一个会让 Agent 提议接受（只提议，研究员在卡片上确认）
  review: [
    'Which factors still need review?',
    'Which suggestions are uncertain?',
    'Which activities have no suitable factor?',
    'Accept the high-confidence matches',
  ],
  // 11/3：加上不确定性（FR-34）和 GHG scope（FR-35）的问题
  results: [
    'What are the main hotspots?',
    'Which activity contributes most, and why?',
    'How reliable is the total?',
    'How much is Scope 1, 2 and 3?',
  ],
}
const DEFAULT_SUGGESTIONS = ['What does this study cover?', 'How far is the factor review?', 'What are the main hotspots?']

// 最近几轮问答作为追问的上下文（和后端 MAX_HISTORY 一致；字数上限由后端管）
const HISTORY = 10

// “How this was found” 里每一步的说法；等回答时也用它显示“正在查什么”
function describeStep(s: { tool: string; args: Record<string, unknown> }): string {
  const a = s.args
  const text: Record<string, string> = {
    overview: 'Overview of the study',
    find_activities: `Activities matching “${String(a.text ?? '')}”`,
    activity_details: `Details of activity ${String(a.activity_id ?? '')}`,
    review_status: 'Factor review status',
    assumptions: 'Assumptions behind the quantities',
    data_issues: 'Open data problems',
    hotspots: 'Hotspots by stage',
    top_activities: 'Largest contributors',
    sensitivity: a.activity_id ? `Sensitivity of activity ${String(a.activity_id)}` : 'Activities most sensitive to the factor choice',
    completeness: 'Activities not counted in the result',
    uncertainty: 'The 95% range of the total',
    ghg_scopes: 'Totals by GHG scope',
    methodology: `Method notes on “${String(a.question ?? '')}”`,
    propose_accept_suggestions: 'Suggestions that could be accepted (nothing changed)',
  }
  return text[s.tool] ?? s.tool
}

// 回答下面的小条形图（11/3）：占比画绝对比例；变化按最大的那条缩放，负的用灰色。
// 名字那一列宽一些（用户反馈：两条都截成 “Employee Commute - …” 分不清）
function AnswerChart({ chart }: { chart: AskChart }) {
  const max = Math.max(...chart.rows.map((r) => Math.abs(r.value)), 1e-12)
  return (
    <div
      role="figure"
      aria-label={chart.title}
      style={{ margin: '12px 0 4px', padding: '12px 14px', border: `1px solid ${C.lineSoft}`, borderRadius: 10 }}
    >
      <div style={{ fontSize: 12.5, color: C.muted, marginBottom: 8 }}>{chart.title}</div>
      {chart.rows.map((r, i) => (
        <div
          key={i}
          style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1.4fr) minmax(0, 1fr) 52px', gap: 10, alignItems: 'center', margin: '5px 0' }}
        >
          <Typography.Text style={{ fontSize: 13, color: C.soft }} ellipsis={{ tooltip: r.label }}>
            {r.label}
          </Typography.Text>
          <Bar
            height={9}
            share={chart.kind === 'share' ? r.value : Math.abs(r.value) / max}
            color={chart.kind === 'change' && r.value < 0 ? C.faint : C.leafSoft}
          />
          <Mono muted style={{ textAlign: 'right', fontSize: 12.5 }}>
            {r.text}
          </Mono>
        </div>
      ))}
    </div>
  )
}

interface Turn {
  question: string
  answer?: AskAnswer
  error?: string
  looking?: string // 等回答时：正在查什么（最后一步）
  partial?: string // 等回答时：已经到达的回答文字
}

const REASONS: [FeedbackReason, string][] = [
  ['wrong_number', 'A number is wrong'],
  ['wrong_activity', 'Wrong activity'],
  ['not_answered', 'Did not answer the question'],
  ['other', 'Something else'],
]

// 12/25 回答右下角的 👍 / 👎：选中的那个变色（👍 绿、👎 琥珀）
function Thumbs({ value, onChange, disabled }: { value: 'up' | 'down' | null; onChange: (v: 'up' | 'down') => void; disabled: boolean }) {
  const one = (v: 'up' | 'down', label: string) => {
    const on = value === v
    return (
      <Tooltip title={label}>
        <Button
          type="text"
          size="small"
          aria-label={label}
          aria-pressed={on}
          disabled={disabled}
          onClick={() => onChange(v)}
          icon={<Icon name={v === 'up' ? 'thumbUp' : 'thumbDown'} size={15} />}
          style={{
            color: on ? (v === 'up' ? C.leaf : C.amber) : C.muted,
            background: on ? (v === 'up' ? C.leafTint : C.amberTint) : undefined,
          }}
        />
      </Tooltip>
    )
  }
  return (
    <span style={{ display: 'inline-flex', gap: 2 }}>
      {one('up', 'Helpful')}
      {one('down', 'Not helpful')}
    </span>
  )
}

function Answer({ turn, datapointId, onChanged }: { turn: Turn; datapointId: number; onChanged?: () => void }) {
  const [open, setOpen] = useState(false)
  // 12/25 回答的 👍 / 👎：👍 直接存；👎 先问哪里错了（可选写一句），点 Send 才存
  const [rating, setRating] = useState<'up' | 'down' | null>(null)
  const [reason, setReason] = useState<FeedbackReason | null>(null)
  const [comment, setComment] = useState('')
  const [saved, setSaved] = useState<'up' | 'down' | null>(null)
  const [sending, setSending] = useState(false)
  const [feedbackError, setFeedbackError] = useState<string | null>(null)
  const a = turn.answer
  async function send(value: 'up' | 'down') {
    if (!a) return
    setSending(true)
    setFeedbackError(null)
    try {
      await rateAnswer(datapointId, {
        question: turn.question,
        answer: a.answer,
        tools: a.steps.map((s) => s.tool),
        activity_ids: a.activities.map((x) => x.activity_id),
        rating: value,
        reason: value === 'down' ? reason : null,
        comment: value === 'down' ? comment : null,
      })
      setSaved(value)
    } catch (e: unknown) {
      setFeedbackError(e instanceof ApiError ? e.message : 'Could not save the rating.')
    } finally {
      setSending(false)
    }
  }
  function rate(value: 'up' | 'down') {
    if (saved) return // 一条回答只评一次
    setRating(value)
    if (value === 'up') void send('up')
  }
  return (
    <div style={{ marginBottom: 22 }}>
      <div
        style={{
          marginLeft: 'auto',
          width: 'fit-content',
          maxWidth: '85%',
          background: C.leafTint,
          borderRadius: '12px 12px 2px 12px',
          padding: '8px 13px',
          marginBottom: 10,
        }}
      >
        {turn.question}
      </div>
      {turn.error && <Alert type="error" showIcon title={turn.error} />}
      {!a && !turn.error && turn.partial && <div style={{ lineHeight: 1.6, whiteSpace: 'pre-wrap' }}>{turn.partial}</div>}
      {!a && !turn.error && !turn.partial && (
        <span style={{ display: 'inline-flex', gap: 10, alignItems: 'center', color: C.muted, fontSize: 13.5 }}>
          <Spin size="small" /> {turn.looking ? `${turn.looking}…` : 'Looking it up…'}
        </span>
      )}
      {a && (
        <>
          <div style={{ lineHeight: 1.6, whiteSpace: 'pre-wrap' }}>{a.answer}</div>
          {/* 12/14：回答里有数字核对不上（后端已让模型重答过一次）→ 小字提醒，不悄悄放过 */}
          {a.unverified_numbers && a.unverified_numbers.length > 0 && (
            <div role="note" style={{ marginTop: 8, fontSize: 12.5, color: C.amber }}>
              Could not trace {a.unverified_numbers.length === 1 ? 'this number' : 'these numbers'} to the study data:{' '}
              {a.unverified_numbers.map((n) => n.toLocaleString('en-US')).join(', ')}. Check before using.
            </div>
          )}
          {/* 12/18 Agent 提议的动作：研究员确认后才执行 */}
          {a.proposal && <ProposalCard datapointId={datapointId} proposal={a.proposal} onChanged={onChanged} />}
          {a.chart && a.chart.rows.length > 0 && <AnswerChart chart={a.chart} />}
          {a.activities.length > 0 && (
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center', marginTop: 10, fontSize: 12.5, color: C.muted }}>
              Based on
              {a.activities.map((x) => (
                <Tooltip key={x.activity_id} title={x.stage ?? undefined}>
                  <span style={{ border: `1px solid ${C.line}`, background: C.canvas, borderRadius: 7, padding: '2px 8px', color: C.leaf }}>
                    {x.name}
                  </span>
                </Tooltip>
              ))}
            </div>
          )}
          {/* 12/14 方法说明（RAG）：回答依据的小节，和 Based on 同样的小标签；悬停看文件 */}
          {a.sources && a.sources.length > 0 && (
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center', marginTop: 10, fontSize: 12.5, color: C.muted }}>
              From the method notes
              {a.sources.map((x) => (
                <Tooltip key={x.label} title={x.path}>
                  <span style={{ border: `1px solid ${C.line}`, background: C.canvas, borderRadius: 7, padding: '2px 8px', color: C.leaf }}>
                    {x.label}
                  </span>
                </Tooltip>
              ))}
            </div>
          )}
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginTop: 8 }}>
            {a.steps.length > 0 ? (
              <Button type="link" size="small" style={{ padding: 0, height: 'auto', fontSize: 12.5 }} onClick={() => setOpen((v) => !v)}>
                {open ? '▾' : '▸'} How this was found · {a.steps.length} look-up{a.steps.length === 1 ? '' : 's'}
              </Button>
            ) : (
              <span />
            )}
            <Thumbs value={rating} onChange={rate} disabled={sending} />
          </div>
          {open && a.steps.length > 0 && (
            <ol style={{ margin: '8px 0 0', padding: '10px 14px 10px 32px', background: C.canvas, borderRadius: 9, fontSize: 13, color: C.soft, lineHeight: 1.8 }}>
              {a.steps.map((s, i) => (
                <li key={i}>
                  {describeStep(s)}
                  {s.error && <span style={{ color: C.muted }}> — not available: {s.error}</span>}
                </li>
              ))}
            </ol>
          )}
          {saved && (
            <div style={{ textAlign: 'right', fontSize: 12, color: C.muted, marginTop: 2 }}>
              {saved === 'up' ? 'Thanks — saved as helpful' : 'Thanks — saved for review'}
            </div>
          )}
          {feedbackError && <div style={{ textAlign: 'right', fontSize: 12, color: C.red, marginTop: 2 }}>{feedbackError}</div>}
          {rating === 'down' && !saved && (
            <div style={{ marginTop: 10, background: C.canvas, borderRadius: 10, padding: '12px 14px', fontSize: 13.5 }}>
              <b>What was wrong?</b>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 6 }}>
                {REASONS.map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    className={`ask-chip${reason === key ? ' on' : ''}`}
                    aria-pressed={reason === key}
                    onClick={() => setReason(key)}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <Input.TextArea
                aria-label="What the right answer should say"
                placeholder="Optional: what the right answer should say"
                autoSize={{ minRows: 2, maxRows: 5 }}
                maxLength={2000}
                value={comment}
                onChange={(e) => setComment(e.target.value)}
                style={{ marginTop: 10 }}
              />
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 10 }}>
                <Button size="small" onClick={() => setRating(null)} disabled={sending}>
                  Cancel
                </Button>
                <Button size="small" type="primary" loading={sending} onClick={() => send('down')}>
                  Send
                </Button>
              </div>
              <div style={{ fontSize: 12, color: C.muted, marginTop: 8 }}>
                The question and answer are kept for your team to review; nothing is sent outside CRADLE.
              </div>
            </div>
          )}
        </>
      )}
    </div>
  )
}

// 推荐问题（11/6 微调）：鼠标移上去 / 键盘选中时变浅绿，看得出能点；等回答时变浅、不能点
const ASK_CSS = `
.ask-chip {
  border: 1px solid ${C.line}; background: ${C.surface}; border-radius: 999px; padding: 5px 12px;
  font-family: inherit; font-size: 13px; color: ${C.soft}; cursor: pointer;
  transition: background 0.15s, border-color 0.15s, color 0.15s;
}
.ask-chip:hover:not(:disabled), .ask-chip:focus-visible {
  background: ${C.leafTint}; border-color: ${C.leafPale}; color: ${C.leaf}; outline: none;
}
.ask-chip:disabled { opacity: 0.5; cursor: default; }
.ask-chip.on { border-color: ${C.leaf}; color: ${C.leaf}; background: ${C.leafTint}; }
.ask-row { flex: 1; min-width: 0; text-align: left; border: 0; background: none; padding: 0; font-family: inherit; cursor: pointer; }
.ask-row:hover .ant-typography, .ask-row:focus-visible .ant-typography { color: ${C.leaf}; }
.ask-row:focus-visible { outline: none; }
`

export default function AskPanel({
  datapoint,
  page,
  onChanged,
}: {
  datapoint: Datapoint | null
  page: Page
  onChanged?: () => void // 12/19 确认 / 撤销了提议：通知 App 刷新审核页和侧栏数字
}) {
  const [turns, setTurns] = useState<Turn[]>([])
  const [text, setText] = useState('')
  const [conversationId, setConversationId] = useState<number | null>(null)
  const [summarized, setSummarized] = useState(0)
  const [view, setView] = useState<'chat' | 'history'>('chat')
  const [history, setHistory] = useState<AskConversation[] | null>(null)
  const busy = turns.some((t) => !t.answer && !t.error)
  const end = useRef<HTMLDivElement>(null)
  const touched = useRef(false) // 研究员已经开始问 / 选了别的对话：上次的对话晚到了也不盖掉
  const datapointId = datapoint?.id

  useEffect(() => {
    end.current?.scrollIntoView?.({ block: 'end' })
  }, [turns])

  // 打开面板：接着上次的对话（没有或取不到就是空的新对话）
  useEffect(() => {
    if (datapointId === undefined) return
    let live = true
    listAskConversations(datapointId)
      .then((list) => (list.length && live && !touched.current ? getAskConversation(list[0].id) : null))
      .then((c) => {
        if (c && live && !touched.current) show(c.id, c.items, c.summarized_turns)
      })
      .catch(() => {})
    return () => {
      live = false
    }
  }, [datapointId])

  function show(id: number | null, items: { question: string; answer: AskAnswer }[], summarizedTurns: number) {
    setTurns(items.map((t) => ({ question: t.question, answer: t.answer })))
    setConversationId(id)
    setSummarized(summarizedTurns)
    setView('chat')
  }

  function newChat() {
    touched.current = true
    show(null, [], 0)
  }

  async function openHistory() {
    setView('history')
    try {
      setHistory(await listAskConversations(datapointId!))
    } catch {
      setHistory([])
    }
  }

  async function openConversation(id: number) {
    touched.current = true
    try {
      const c = await getAskConversation(id)
      show(c.id, c.items, c.summarized_turns)
    } catch {
      setHistory((h) => (h ?? []).filter((x) => x.id !== id)) // 已经被删了（别的窗口）
    }
  }

  async function removeConversation(id: number) {
    try {
      await deleteAskConversation(id)
    } catch {
      return
    }
    setHistory((h) => (h ?? []).filter((x) => x.id !== id))
    if (id === conversationId) {
      setTurns([])
      setConversationId(null)
      setSummarized(0)
    }
  }

  if (!datapoint) {
    return <Alert type="info" showIcon title="Choose a study in the side bar to ask about it." />
  }
  const dp = datapoint

  async function send(question: string) {
    const q = question.trim()
    if (!q || busy) return
    touched.current = true
    setText('')
    // 追问的上下文：有服务器上的对话时服务器自己取；否则带前面答出来了的几轮（出错的不带）
    const earlier: AskTurn[] = conversationId
      ? []
      : turns
      .filter((t) => t.answer)
      .slice(-HISTORY)
      .map((t) => ({ question: t.question, answer: t.answer!.answer }))
    setTurns((ts) => [...ts, { question: q }])
    const update = (patch: (t: Turn) => Partial<Turn>) =>
      setTurns((ts) => ts.map((t, i) => (i === ts.length - 1 ? { ...t, ...patch(t) } : t)))
    try {
      const answer = await askQuestionStream(
        dp.id,
        q,
        PAGE_CODE[page],
        earlier,
        {
          onStep: (s) => update(() => ({ looking: describeStep(s) })),
          onText: (piece) => update((t) => ({ partial: (t.partial ?? '') + piece })),
          onReset: () => update(() => ({ partial: undefined })),
        },
        conversationId,
      )
      update(() => ({ answer, partial: undefined }))
      if (answer.conversation_id) setConversationId(answer.conversation_id)
      setSummarized(answer.summarized_turns ?? 0)
    } catch (e) {
      update(() => ({ error: e instanceof ApiError ? e.message : 'Could not get an answer.', partial: undefined }))
    }
  }

  const suggestions = SUGGESTIONS[page] ?? DEFAULT_SUGGESTIONS
  const empty = !text.trim()
  const link = { padding: 0, height: 'auto', fontSize: 12.5 } as const
  if (view === 'history') {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
        <style>{ASK_CSS}</style>
        <div
          style={{ display: 'flex', justifyContent: 'space-between', paddingBottom: 10, borderBottom: `1px solid ${C.lineSoft}` }}
        >
          <Button type="link" size="small" style={link} onClick={() => setView('chat')}>
            <Icon name="back" size={14} /> Back to chat
          </Button>
          <Button type="link" size="small" style={link} onClick={newChat}>
            New chat
          </Button>
        </div>
        <div style={{ flex: 1, overflowY: 'auto', paddingRight: 4 }}>
          {history === null && <Spin size="small" style={{ display: 'block', margin: '24px auto' }} />}
          {history?.length === 0 && (
            <Typography.Paragraph style={{ fontSize: 13.5, color: C.muted, marginTop: 14 }}>
              No saved conversations for {dp.name} yet.
            </Typography.Paragraph>
          )}
          {history?.map((c) => (
            <div
              key={c.id}
              style={{ display: 'flex', gap: 10, alignItems: 'flex-start', padding: '11px 0', borderBottom: `1px solid ${C.lineSoft}` }}
            >
              <button type="button" className="ask-row" onClick={() => openConversation(c.id)}>
                <Typography.Text strong ellipsis={{ tooltip: c.title }} style={{ display: 'block', fontSize: 13.5 }}>
                  {c.title}
                </Typography.Text>
                <span style={{ fontSize: 12.5, color: C.muted }}>
                  {c.turns} {c.turns === 1 ? 'question' : 'questions'}
                  {c.updated_at && ` · ${whenText(c.updated_at)}`}
                  {c.id === conversationId && ' · current'}
                </span>
              </button>
              {/* 12/25 用户：删除要先确认，不能点了就删 */}
              <Popconfirm
                title="Delete this conversation?"
                description="It can't be restored."
                okText="Delete"
                okButtonProps={{ danger: true }}
                placement="bottomRight"
                onConfirm={() => removeConversation(c.id)}
              >
                <Tooltip title="Delete">
                  <Button
                    type="text"
                    size="small"
                    aria-label={`Delete “${c.title}”`}
                    icon={<Icon name="trash" size={15} />}
                    style={{ color: C.muted, flex: 'none' }}
                  />
                </Tooltip>
              </Popconfirm>
            </div>
          ))}
          {history && history.length > 0 && (
            <div style={{ fontSize: 12.5, color: C.muted, paddingTop: 10 }}>
              Only you can see your conversations. The last 30 are kept in this list.
            </div>
          )}
        </div>
      </div>
    )
  }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
      <style>{ASK_CSS}</style>
      <div style={{ flex: 1, overflowY: 'auto', paddingRight: 4 }}>
        {summarized > 0 && (
          <div style={{ fontSize: 12.5, color: C.muted, paddingBottom: 8, marginBottom: 4, borderBottom: `1px solid ${C.lineSoft}` }}>
            Earlier questions in this chat are summarised to keep answers focused.
          </div>
        )}
        {turns.length === 0 && (
          // 11/6 微调：说明字大一点、颜色深一点、行距松一点，更好读
          <Typography.Paragraph style={{ fontSize: 14, color: C.soft, lineHeight: 1.65, marginTop: 2 }}>
            Ask about the data, the factor review or the results of {dp.name}. Answers use only this study; every number
            comes from the calculation, and the activities an answer is based on are listed under it. You can ask
            follow-up questions; your conversations are saved under History.
          </Typography.Paragraph>
        )}
        {turns.map((t, i) => (
          <Answer key={i} turn={t} datapointId={dp.id} onChanged={onChanged} />
        ))}
        <div ref={end} />
      </div>
      {/* 11/6 用户：输入框太贴底 → 底部多留 12px，和上面的间距协调 */}
      <div style={{ borderTop: `1px solid ${C.lineSoft}`, paddingTop: 16, paddingBottom: 12 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12.5, color: C.muted, marginBottom: 8 }}>
          Try asking
          <span>
            <Button type="link" size="small" disabled={busy} style={link} onClick={openHistory}>
              History
            </Button>
            {turns.length > 0 && (
              <>
                <span style={{ margin: '0 6px' }}>·</span>
                <Button type="link" size="small" disabled={busy} style={link} onClick={newChat}>
                  New chat
                </Button>
              </>
            )}
          </span>
        </div>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginBottom: 16 }}>
          {suggestions.map((s) => (
            <button key={s} type="button" className="ask-chip" disabled={busy} onClick={() => send(s)}>
              {s}
            </button>
          ))}
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <Input
            aria-label="Question"
            placeholder={`Ask a question about ${dp.name}…`}
            maxLength={500}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onPressEnter={() => send(text)}
          />
          <Button
            type="primary"
            loading={busy}
            disabled={empty}
            onClick={() => send(text)}
            // 没输入时和输入框同样的浅边框（默认是灰底灰边，和输入框不像一组）；输入后才是绿色实心
            style={empty && !busy ? { background: C.surface, borderColor: C.line, color: C.faint } : undefined}
          >
            Ask
          </Button>
        </div>
      </div>
    </div>
  )
}
