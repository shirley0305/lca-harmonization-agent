import { useCallback, useEffect, useState } from 'react'
import { Alert, Button, Form, Input, Modal, Segmented, Select, Spin } from 'antd'
import {
  addFeedbackToTestSet,
  ApiError,
  getAskFeedback,
  reviewFeedback,
  type AskFeedback,
  type AskFeedbackList,
  type FeedbackReason,
  type FeedbackStatus,
} from './api'
import Icon from './Icon'
import { C, NUM } from './theme'
import { Card, EditorOnly } from './ui'

// AI evaluation 页最后一张（12/25，照用户确认的效果图 2、3）：研究员在问答里点的 👍 / 👎。
// 待审核的可以“Add to test set”（填应该用的工具、回答里必须有的数）→ scripts/evaluate_ask.py 每次都跑它；
// 或 Dismiss。题目只在这台机器的数据库里，不进公开仓库。

const REASON_TEXT: Record<FeedbackReason, string> = {
  wrong_number: 'Wrong number',
  wrong_activity: 'Wrong activity',
  not_answered: 'Did not answer',
  other: 'Something else',
}

function RatingTag({ f }: { f: AskFeedback }) {
  const up = f.rating === 'up'
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 5,
        whiteSpace: 'nowrap',
        fontSize: 12.5,
        padding: '2px 8px',
        borderRadius: 7,
        color: up ? C.leaf : C.amber,
        background: up ? C.leafTint : C.amberTint,
      }}
    >
      <Icon name={up ? 'thumbUp' : 'thumbDown'} size={13} />
      {up ? 'Helpful' : f.reason ? REASON_TEXT[f.reason] : 'Not helpful'}
    </span>
  )
}

const when = (iso: string | null) => {
  if (!iso) return ''
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000)
  return days <= 0 ? 'today' : days === 1 ? 'yesterday' : days < 30 ? `${days} days ago` : new Date(iso).toLocaleDateString('en-GB')
}

// 等宽又紧凑：组内改成 inline-grid，每列 1fr = 最宽那一格的宽度
const SEG_CSS = `
.fb-seg .ant-segmented-group { display: inline-grid; grid-auto-flow: column; grid-auto-columns: 1fr; }
.fb-seg .ant-segmented-item { width: 100%; }
.fb-seg .ant-segmented-item-label { text-align: center; }
`

const CLIP = 140
const clip = (s: string, n = CLIP) => (s.length > n ? `${s.slice(0, n).trimEnd()}…` : s)
const unique = (xs: string[]) => [...new Set(xs)]

export default function FeedbackCard() {
  const [status, setStatus] = useState<FeedbackStatus>('new')
  const [data, setData] = useState<AskFeedbackList | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [adding, setAdding] = useState<AskFeedback | null>(null)
  const [busy, setBusy] = useState<number | null>(null)
  const [expanded, setExpanded] = useState<Set<number>>(new Set()) // 点了 Show all 的回答
  const toggle = (id: number) =>
    setExpanded((cur) => {
      const next = new Set(cur)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })

  const load = useCallback((s: FeedbackStatus) => {
    getAskFeedback(s)
      .then((d) => {
        setData(d)
        setError(null)
      })
      .catch((e: unknown) => setError(e instanceof ApiError ? e.message : 'Could not load the ratings.'))
  }, [])
  useEffect(() => load(status), [load, status])

  async function act(f: AskFeedback, action: 'dismiss' | 'reopen') {
    setBusy(f.id)
    try {
      await reviewFeedback(f.id, action)
      load(status)
    } catch (e: unknown) {
      setError(e instanceof ApiError ? e.message : 'Could not save.')
    } finally {
      setBusy(null)
    }
  }

  const title = 'Which answers did researchers rate?'
  const c = data?.counts
  const rated = c ? c.up + c.down : 0
  return (
    <Card title={title} padding="6px 24px 20px" ariaLabel={title}>
      <style>{SEG_CSS}</style>
      <p style={{ margin: '0 0 14px', color: C.muted, fontSize: 13.5, lineHeight: 1.45 }}>
        <span style={{ color: C.leaf, fontWeight: 600 }}>● Live.</span> From the helpful / not helpful buttons under Ask answers
        here. A rated answer can be added to the assistant&apos;s test set, so the evaluation script checks it every time the
        assistant changes.
        {c && rated > 0 && (
          <span style={{ display: 'block', marginTop: 4, ...NUM }}>
            {rated} rated · {c.up} helpful · {c.down} not helpful · {c.added} in the test set
          </span>
        )}
      </p>
      {error && <Alert type="error" showIcon title={error} style={{ marginBottom: 12 }} />}
      {!data && !error && <Spin />}
      {data && (
        <>
          <Segmented<FeedbackStatus>
            value={status}
            onChange={setStatus}
            // 12/25 用户：三个标签要一样宽，但不要拉长 → 每格都按最长的那个标签的宽度（inline-grid + 1fr）
            className="fb-seg"
            style={{ marginBottom: 12, maxWidth: '100%' }}
            options={[
              { value: 'new', label: `To review ${data.counts.new}` },
              { value: 'added', label: `In the test set ${data.counts.added}` },
              { value: 'dismissed', label: `Dismissed ${data.counts.dismissed}` },
            ]}
          />
          {data.items.length === 0 ? (
            <p style={{ margin: '4px 0 0', color: C.soft, fontSize: 14 }}>
              {status === 'new'
                ? rated === 0
                  ? 'No answers rated yet. Rate an answer in Ask with the thumbs under it and it appears here.'
                  : 'Nothing left to review.'
                : status === 'added'
                  ? 'No questions added yet.'
                  : 'Nothing dismissed.'}
            </p>
          ) : (
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
              <thead>
                <tr style={{ background: C.canvas, color: C.muted, fontSize: 13, textAlign: 'left' }}>
                  {['Rating', 'Question and answer', 'Study', ''].map((h, i) => (
                    <th key={h || i} style={{ fontWeight: 500, padding: '9px 10px', borderBottom: `1px solid ${C.line}` }}>
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.items.map((f) => {
                  const cell: React.CSSProperties = { padding: '11px 10px', borderBottom: `1px solid ${C.lineSoft}`, verticalAlign: 'top' }
                  return (
                    <tr key={f.id}>
                      <td style={{ ...cell, width: 150 }}>
                        <RatingTag f={f} />
                      </td>
                      <td style={cell}>
                        <div style={{ fontWeight: 500 }}>{f.question}</div>
                        <div style={{ fontSize: 13, color: C.muted, marginTop: 2 }}>
                          “{expanded.has(f.id) ? f.answer : clip(f.answer)}”
                          {f.answer.length > CLIP && (
                            <Button
                              type="link"
                              size="small"
                              style={{ padding: '0 4px', height: 'auto', fontSize: 13 }}
                              onClick={() => toggle(f.id)}
                            >
                              {expanded.has(f.id) ? 'Show less' : 'Show all'}
                            </Button>
                          )}{' '}
                          · {f.tools.length ? unique(f.tools).join(', ') : 'no look-ups'}
                        </div>
                        {f.comment && <div style={{ fontSize: 13, color: C.soft, marginTop: 2 }}>Note: {f.comment}</div>}
                        {f.status === 'added' && (
                          <div style={{ fontSize: 13, color: C.leaf, marginTop: 2 }}>
                            Checks: {f.expected_tools?.length ? `uses ${f.expected_tools.join(' or ')}` : 'any tools'}
                            {f.expected_numbers?.length ? `; mentions ${f.expected_numbers.join(', ')}` : ''}; every number traceable
                          </div>
                        )}
                      </td>
                      <td style={{ ...cell, width: 190, fontSize: 13, color: C.muted }}>
                        {/* 12/25：研究名一行、时间一行（原来研究名和时间挤在一行会断在中间） */}
                        <div style={{ color: C.soft }}>{f.study}</div>
                        <div>{when(f.created_at)}</div>
                      </td>
                      <td style={{ ...cell, width: 1, whiteSpace: 'nowrap' }}>
                        {/* 12/25 截图检查：两个按钮放一行（列宽按按钮自己算） */}
                        <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
                          {f.status === 'new' && (
                            <>
                              <EditorOnly>
                                <Button type="primary" disabled={busy === f.id} onClick={() => setAdding(f)}>
                                  Add to test set
                                </Button>
                              </EditorOnly>
                              <EditorOnly>
                                <Button loading={busy === f.id} onClick={() => act(f, 'dismiss')}>
                                  Dismiss
                                </Button>
                              </EditorOnly>
                            </>
                          )}
                          {f.status !== 'new' && (
                            <EditorOnly>
                              <Button loading={busy === f.id} onClick={() => act(f, 'reopen')}>
                                {f.status === 'added' ? 'Remove from test set' : 'Back to review'}
                              </Button>
                            </EditorOnly>
                          )}
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          )}
        </>
      )}
      {adding && data && (
        <AddModal
          f={adding}
          tools={data.tools}
          onClose={() => setAdding(null)}
          onSaved={() => {
            setAdding(null)
            load(status)
          }}
        />
      )}
    </Card>
  )
}

interface Values {
  question: string
  tools: string[]
  numbers: string
}

function parseNumbers(text: string): number[] | null {
  const parts = text
    .split(/[,;\s]+/)
    .map((x) => x.trim())
    .filter(Boolean)
  const out = parts.map((x) => Number(x.replace(/,/g, '')))
  return out.some((n) => !Number.isFinite(n)) ? null : out
}

function AddModal({ f, tools, onClose, onSaved }: { f: AskFeedback; tools: string[]; onClose: () => void; onSaved: () => void }) {
  const [form] = Form.useForm<Values>()
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const study = f.study.split(' / ').pop()

  async function submit(v: Values) {
    const numbers = parseNumbers(v.numbers ?? '')
    if (numbers === null) {
      setError('Numbers must be written like 67.7, 12')
      return
    }
    setSaving(true)
    setError(null)
    try {
      await addFeedbackToTestSet(f.id, { question: v.question, expected_tools: v.tools ?? [], expected_numbers: numbers })
      onSaved()
    } catch (e: unknown) {
      setError(e instanceof ApiError ? e.message : 'Could not add the question.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal
      open
      title="Add to the assistant's test set"
      okText="Add to test set"
      onOk={() => form.submit()}
      confirmLoading={saving}
      onCancel={onClose}
      width={560}
      destroyOnHidden
    >
      <p style={{ color: C.muted, fontSize: 13.5, marginTop: 0 }}>
        How this question should be answered next time. The evaluation script runs it on {study}.
      </p>
      {error && <Alert type="error" showIcon title={error} style={{ marginBottom: 12 }} />}
      <Form<Values>
        form={form}
        layout="vertical"
        onFinish={submit}
        initialValues={{
          question: f.question,
          tools: f.rating === 'up' ? unique(f.tools) : [],
          numbers: '',
        }}
      >
        <Form.Item name="question" label="Question" rules={[{ required: true, message: 'Write the question.' }]}>
          <Input.TextArea autoSize={{ minRows: 1, maxRows: 4 }} maxLength={2000} />
        </Form.Item>
        <Form.Item name="tools" label="Tools it should use (any of)" extra="Leave empty to not check the tools.">
          <Select mode="multiple" aria-label="Tools it should use" options={tools.map((t) => ({ value: t, label: t }))} />
        </Form.Item>
        <Form.Item
          name="numbers"
          label="Numbers the answer must contain (optional)"
          extra="Checked within 1%, the same way as the built-in questions. Leave empty to check only the tools and that every number is traceable."
        >
          <Input placeholder="e.g. 67.7" aria-label="Numbers the answer must contain" />
        </Form.Item>
      </Form>
    </Modal>
  )
}
