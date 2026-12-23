import { useCallback, useEffect, useState } from 'react'
import { Alert, Button, Drawer, Input, Modal, Popover, Select, Spin, Tooltip, message } from 'antd'
import {
  approveOutline,
  continueReport,
  discardReport,
  downloadReport,
  getReport,
  redraftSection,
  startReport,
  type ReportSection,
  type ReportSectionPlan,
  type ReportState,
  type ReportSummary,
  type ReportTable,
} from './api'
import Icon from './Icon'
import Status from './Status'
import { C, FONT_DISPLAY, NUM } from './theme'
import { EditorOnly } from './ui'

// 12/21（11 的 ⑤）报告草稿：Results 页右上角 Draft report 打开这个抽屉（用户：不单独开页面）。
// 后端是一张 LangGraph 图：planner 出大纲 → 停下等研究员确认（interrupt，状态存在 checkpoint）→ 每节一个 writer
// 并行写 → checker 用代码核对数字。关掉抽屉不丢进度；后端重启后可以 Continue。

const POLL_MS = 1500
const BUSY: ReportState['status'][] = ['planning', 'writing']

const STEPS = [
  ['Plan', 'The planner proposes an outline'],
  ['Your review', 'Approve or edit the outline'],
  ['Write', 'One writer per section, in parallel'],
  ['Check', 'Every number against the results'],
] as const

function stepNow(s: ReportState['status']): number {
  return { none: -1, planning: 0, review: 1, writing: 2, stopped: 2, done: 4 }[s]
}

function Steps({ status }: { status: ReportState['status'] }) {
  const now = stepNow(status)
  return (
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: 'repeat(4, 1fr)',
        background: C.surface,
        border: `1px solid ${C.line}`,
        borderRadius: 12,
        overflow: 'hidden',
        marginBottom: 16,
      }}
    >
      {STEPS.map(([name, what], i) => (
        <div
          key={name}
          style={{
            padding: '12px 16px',
            borderRight: i < 3 ? `1px solid ${C.lineSoft}` : undefined,
            background: i === now ? C.canvas : undefined,
            fontSize: 13,
            color: C.muted,
          }}
        >
          <div style={{ fontWeight: 600, fontSize: 13.5, color: i < now ? C.leaf : i === now ? C.ink : C.soft }}>
            {i < now ? '✓ ' : ''}
            {i + 1}. {name}
          </div>
          {what}
        </div>
      ))}
    </div>
  )
}

// 正文里的数：在结果里找不到的（checker 标出）琥珀色底；其余核对过的数下面一条点线
const NUMBER = /(?<![\w.])[-+]?\d[\d,]*(?:\.\d+)?(?![\w])/g
const isChecked = (n: number) => !(Number.isInteger(n) && (Math.abs(n) <= 20 || (n >= 1900 && n <= 2100)))

function Marked({ text, flags, against = 'the results' }: { text: string; flags: number[]; against?: string }) {
  const parts: React.ReactNode[] = []
  let last = 0
  for (const m of text.matchAll(NUMBER)) {
    const n = Number(m[0].replace(/,/g, ''))
    const i = m.index ?? 0
    parts.push(text.slice(last, i))
    if (flags.some((f) => Math.abs(f - n) < 1e-9)) {
      parts.push(
        <Tooltip key={i} title={`Not found in ${against}`}>
          <mark style={{ background: C.amberTint, borderBottom: `1.5px solid ${C.amber}`, borderRadius: 3, padding: '0 2px', color: 'inherit' }}>
            {m[0]}
          </mark>
        </Tooltip>,
      )
    } else if (isChecked(n)) {
      parts.push(
        <span key={i} title={`Checked against ${against}`} style={{ borderBottom: `1.5px dotted ${C.leafSoft}`, ...NUM }}>
          {m[0]}
        </span>,
      )
    } else {
      parts.push(m[0])
    }
    last = i + m[0].length
  }
  parts.push(text.slice(last))
  return <>{parts}</>
}

function countChecked(text: string): number {
  return [...text.matchAll(NUMBER)].filter((m) => isChecked(Number(m[0].replace(/,/g, '')))).length
}

// ---- 大纲（等研究员确认） ----

function OutlineEditor({
  state,
  onApprove,
  busy,
}: {
  state: ReportState
  onApprove: (sections: ReportSectionPlan[]) => void
  busy: boolean
}) {
  const [rows, setRows] = useState<ReportSectionPlan[]>(state.outline)
  const set = (i: number, patch: Partial<ReportSectionPlan>) =>
    setRows((rs) => rs.map((r, j) => (j === i ? { ...r, ...patch } : r)))
  const move = (i: number, d: number) =>
    setRows((rs) => {
      const out = [...rs]
      ;[out[i], out[i + d]] = [out[i + d], out[i]]
      return out
    })
  const valid = rows.length > 0 && rows.every((r) => r.title.trim())
  return (
    <div style={{ background: C.surface, border: `1px solid ${C.line}`, borderRadius: 14, padding: '20px 24px' }}>
      <div style={{ fontWeight: 600, fontSize: 16 }}>Proposed outline · {rows.length} sections</div>
      <div style={{ color: C.muted, fontSize: 13.5, marginTop: 2 }}>
        {state.planned_by === 'default'
          ? 'The planner could not answer, so this is the standard outline.'
          : 'The planner read the study and proposed these sections.'}{' '}
        Rename, reorder, remove or add a section, then approve. Nothing is written until you approve.
      </div>
      <div style={{ marginTop: 12 }}>
        {rows.map((r, i) => (
          <div
            key={i}
            style={{ display: 'grid', gridTemplateColumns: '22px 1fr auto', gap: 10, padding: '12px 0', borderTop: `1px solid ${C.lineSoft}` }}
          >
            <span style={{ color: C.muted, fontSize: 13, paddingTop: 5, ...NUM }}>{i + 1}</span>
            <div style={{ display: 'grid', gap: 6 }}>
              <Input
                aria-label={`Section ${i + 1} title`}
                value={r.title}
                onChange={(e) => set(i, { title: e.target.value })}
                style={{ fontWeight: 600 }}
              />
              <Input.TextArea
                aria-label={`Section ${i + 1} brief`}
                value={r.brief}
                onChange={(e) => set(i, { brief: e.target.value })}
                autoSize={{ minRows: 1, maxRows: 4 }}
                placeholder="What this section covers"
              />
              <Select
                mode="multiple"
                size="small"
                aria-label={`Section ${i + 1} data`}
                value={r.sources}
                onChange={(v) => set(i, { sources: v })}
                options={state.sources.map((s) => ({ value: s.name, label: s.name.replace(/_/g, ' '), title: s.description }))}
                placeholder="Data the writer gets"
              />
            </div>
            <span style={{ display: 'flex', gap: 2, alignItems: 'flex-start' }}>
              <Tooltip title="Move up">
                <Button type="text" size="small" aria-label={`Move section ${i + 1} up`} disabled={i === 0} onClick={() => move(i, -1)} icon={<Icon name="chevronUp" size={16} />} />
              </Tooltip>
              <Tooltip title="Move down">
                <Button type="text" size="small" aria-label={`Move section ${i + 1} down`} disabled={i === rows.length - 1} onClick={() => move(i, 1)} icon={<Icon name="chevron" size={16} />} />
              </Tooltip>
              <Tooltip title="Remove section">
                <Button type="text" size="small" aria-label={`Remove section ${i + 1}`} onClick={() => setRows((rs) => rs.filter((_, j) => j !== i))} icon={<Icon name="x" size={15} />} style={{ color: C.muted }} />
              </Tooltip>
            </span>
          </div>
        ))}
        <div style={{ borderTop: `1px solid ${C.lineSoft}`, paddingTop: 12 }}>
          <Button size="small" onClick={() => setRows((rs) => [...rs, { title: '', brief: '', sources: ['overview'] }])}>
            + Add section
          </Button>
        </div>
      </div>
      <div style={{ color: C.soft, fontSize: 13, background: C.canvas, borderRadius: 8, padding: '9px 12px', margin: '16px 0 0' }}>
        Paused here and saved: you can close this panel and come back; the draft continues from this step.
      </div>
      <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 16 }}>
        <EditorOnly>
          <Button type="primary" disabled={!valid} loading={busy} onClick={() => onApprove(rows)}>
            Approve outline and write
          </Button>
        </EditorOnly>
      </div>
    </div>
  )
}

// ---- 写作进度 ----

function Writing({ state }: { state: ReportState }) {
  const done = new Set(state.sections.map((s) => s.index))
  return (
    <div style={{ background: C.surface, border: `1px solid ${C.line}`, borderRadius: 14, padding: '20px 24px' }}>
      <div style={{ fontWeight: 600, fontSize: 16 }}>Writing the sections</div>
      <div style={{ color: C.muted, fontSize: 13.5, marginTop: 2 }}>
        Each writer gets only its section's data. Then the checker compares every number with the results.
      </div>
      <div style={{ marginTop: 10 }}>
        {state.outline.map((s, i) => (
          <div key={i} style={{ display: 'flex', justifyContent: 'space-between', padding: '10px 0', borderTop: `1px solid ${C.lineSoft}` }}>
            <span>{s.title}</span>
            {done.has(i) ? <Status tone="done">Done</Status> : <Status tone="idle">Writing…</Status>}
          </div>
        ))}
        <div style={{ display: 'flex', justifyContent: 'space-between', padding: '10px 0', borderTop: `1px solid ${C.lineSoft}` }}>
          <span>
            <b>Summary</b> <span style={{ color: C.muted, fontSize: 13.5 }}>· the editor reads all sections</span>
          </span>
          <Status tone="idle">{done.size >= state.outline.length ? 'Writing…' : 'Waiting'}</Status>
        </div>
      </div>
      <div style={{ color: C.muted, fontSize: 13, textAlign: 'right', marginTop: 8 }}>
        {Math.min(state.written, state.outline.length)} of {state.outline.length} sections
      </div>
    </div>
  )
}

// ---- 写完：目录 + 一节正文 ----

const SUMMARY = -1 // 目录里 Summary 的编号（12/21 editor）

const tocButton = (on: boolean): React.CSSProperties => ({
  display: 'flex',
  width: '100%',
  justifyContent: 'space-between',
  gap: 6,
  border: 0,
  textAlign: 'left',
  padding: '7px 10px',
  borderRadius: 8,
  cursor: 'pointer',
  fontFamily: 'inherit',
  fontSize: 14,
  background: on ? C.leafTint : 'transparent',
  color: on ? C.leaf : C.soft,
  fontWeight: on ? 600 : 400,
})

// 12/21 editor：执行摘要（数字对照各节正文核对）+ 只给研究员看的全文提示（不进 Word），提示里的节名可点
function SummaryView({ summary, sections, onChoose }: { summary: ReportSummary; sections: ReportSection[]; onChoose: (i: number) => void }) {
  const total = countChecked(summary.text)
  const written = sections.filter((x) => !x.error).length
  const indexOf = (title: string) => sections.find((x) => x.title === title)?.index
  return (
    <article>
      <h3 style={{ fontFamily: FONT_DISPLAY, fontSize: 20, margin: '0 0 10px' }}>Executive summary</h3>
      {summary.error ? (
        <Alert type="warning" showIcon title={`The summary was not written: ${summary.error}`} />
      ) : (
        summary.text.split('\n\n').map((p, i) => (
          <p key={i} style={{ lineHeight: 1.7, margin: '0 0 12px' }}>
            <Marked text={p} flags={summary.flags} against="the sections" />
          </p>
        ))
      )}
      {summary.flags.length > 0 && (
        <div style={{ background: C.amberTint, borderRadius: 10, padding: '9px 13px', fontSize: 13.5, color: '#6B4A1A', margin: '4px 0 12px' }}>
          <b>Needs a look:</b> {summary.flags.map((f) => f.toLocaleString('en')).join(', ')} {summary.flags.length === 1 ? 'is' : 'are'} not in
          the sections. Correct it in the Word file.
        </div>
      )}
      {!summary.error && (
        <div style={{ color: C.muted, fontSize: 13 }}>
          Written by the editor after reading all {written} sections · Checked {total - summary.flags.length} of {total} numbers against the
          sections
        </div>
      )}
      {summary.notes.length > 0 && (
        <section aria-label="Notes on the whole draft" style={{ borderTop: `1px solid ${C.line}`, marginTop: 20, paddingTop: 16 }}>
          <div style={{ fontWeight: 600 }}>Notes on the whole draft</div>
          <div style={{ color: C.muted, fontSize: 13 }}>For you only: not in the Word file.</div>
          {summary.notes.map((n, i) => (
            <div key={i} style={{ padding: '12px 0', borderTop: i ? `1px solid ${C.lineSoft}` : undefined, marginTop: i ? 0 : 8 }}>
              <div style={{ fontSize: 14 }}>{n.note}</div>
              <div style={{ display: 'flex', gap: 6, marginTop: 6, flexWrap: 'wrap' }}>
                {n.sections.map((t) => {
                  const idx = indexOf(t)
                  return (
                    <button
                      key={t}
                      type="button"
                      disabled={idx === undefined}
                      onClick={() => idx !== undefined && onChoose(idx)}
                      style={{
                        fontFamily: 'inherit',
                        fontSize: 12.5,
                        color: C.soft,
                        background: C.canvas,
                        border: `1px solid ${C.lineSoft}`,
                        borderRadius: 5,
                        padding: '1px 8px',
                        cursor: idx === undefined ? 'default' : 'pointer',
                      }}
                    >
                      {idx !== undefined ? `${idx + 1} ` : ''}
                      {t}
                    </button>
                  )
                })}
              </div>
            </div>
          ))}
        </section>
      )}
    </article>
  )
}

// 12/23：writer 附带的小表；表里的数和正文一样标（点线 = 核对过、琥珀 = 找不到）
function SectionTable({ table, flags, number }: { table: ReportTable; flags: number[]; number: number }) {
  const cell: React.CSSProperties = { padding: '7px 8px 7px 0', borderTop: `1px solid ${C.lineSoft}`, verticalAlign: 'top' }
  const numeric = (v: string) => /^[-+−]?[\d,.]+%?$/.test(v.trim())
  return (
    <figure style={{ margin: '6px 0 14px' }}>
      <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
        <thead>
          <tr style={{ color: C.muted, fontSize: 13 }}>
            {table.columns.map((c, i) => (
              <th key={i} style={{ fontWeight: 500, padding: '0 8px 6px 0', textAlign: i ? 'right' : 'left' }}>
                {c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.rows.map((r, i) => (
            <tr key={i}>
              {r.map((v, j) => (
                <td key={j} style={{ ...cell, textAlign: j && numeric(v) ? 'right' : 'left' }}>
                  <Marked text={v} flags={flags} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <figcaption style={{ color: C.muted, fontSize: 12.5, marginTop: 6 }}>
        Table {number}.1{table.title ? ` · ${table.title}` : ''} · numbers checked like the text
      </figcaption>
    </figure>
  )
}

function tableCells(t?: ReportTable | null): string {
  return t ? [...t.columns, ...t.rows.flat()].join('\n') : ''
}

function SectionView({ s }: { s: ReportSection }) {
  const total = countChecked(s.text) + countChecked(tableCells(s.table))
  return (
    <article>
      <h3 style={{ fontFamily: FONT_DISPLAY, fontSize: 20, margin: '0 0 10px' }}>
        {s.index + 1} {s.title}
      </h3>
      {s.error ? (
        <Alert type="warning" showIcon title={`This section was not written: ${s.error}`} />
      ) : (
        s.text.split('\n\n').map((p, i) => (
          <p key={i} style={{ lineHeight: 1.7, margin: '0 0 12px' }}>
            <Marked text={p} flags={s.flags} />
          </p>
        ))
      )}
      {!s.error && s.table && <SectionTable table={s.table} flags={s.flags} number={s.index + 1} />}
      {s.flags.length > 0 && (
        <div style={{ background: C.amberTint, borderRadius: 10, padding: '9px 13px', fontSize: 13.5, color: '#6B4A1A', margin: '4px 0 12px' }}>
          <b>Needs a look:</b> {s.flags.map((f) => f.toLocaleString('en')).join(', ')} {s.flags.length === 1 ? 'is' : 'are'} not in the
          results. Redraft the section, or correct the number in the Word file.
        </div>
      )}
      {!s.error && (
        <div style={{ color: C.muted, fontSize: 13 }}>
          Checked {total - s.flags.length} of {total} numbers{s.rewritten ? ' · the checker sent it back once' : ''}
        </div>
      )}
    </article>
  )
}

function Draft({
  sections,
  summary,
  chosen,
  onChoose,
}: {
  sections: ReportSection[]
  summary?: ReportSummary | null
  chosen: number
  onChoose: (i: number) => void
}) {
  const showSummary = chosen === SUMMARY && !!summary
  const s = sections.find((x) => x.index === chosen) ?? sections[0]
  if (!s && !showSummary) return null
  return (
    <div
      style={{
        background: C.surface,
        border: `1px solid ${C.line}`,
        borderRadius: 14,
        padding: '20px 24px',
        display: 'grid',
        gridTemplateColumns: '180px 1fr',
        gap: 24,
      }}
    >
      <nav aria-label="Report sections">
        <div style={{ color: C.muted, fontSize: 13, margin: '0 10px 6px' }}>Sections</div>
        {summary && (
          <>
            <button type="button" onClick={() => onChoose(SUMMARY)} aria-current={showSummary} style={tocButton(showSummary)}>
              <span>Summary</span>
              <span style={{ color: summary.error || summary.flags.length ? C.amber : C.leaf, fontSize: 12.5 }}>
                {summary.error ? '!' : summary.flags.length ? summary.flags.length : '✓'}
              </span>
            </button>
            <div style={{ borderTop: `1px solid ${C.lineSoft}`, margin: '6px 10px' }} />
          </>
        )}
        {sections.map((x) => (
          <button
            key={x.index}
            type="button"
            onClick={() => onChoose(x.index)}
            aria-current={!showSummary && x.index === s?.index}
            style={tocButton(!showSummary && x.index === s?.index)}
          >
            <span>
              {x.index + 1} {x.title}
            </span>
            <span style={{ color: x.error || x.flags.length ? C.amber : C.leaf, fontSize: 12.5 }}>
              {x.error ? '!' : x.flags.length ? x.flags.length : '✓'}
            </span>
          </button>
        ))}
      </nav>
      {showSummary ? (
        <SummaryView summary={summary} sections={sections} onChoose={onChoose} />
      ) : (
        s && <SectionView s={s} />
      )}
    </div>
  )
}

// 12/23：点 Redraft 先弹小框，可以写一句要求（可选）；不写直接 Redraft = 和以前一样
const QUICK = ['Shorter', 'Fewer numbers', 'More plain-language']

function RedraftButton({
  section,
  busy,
  onRedraft,
}: {
  section?: ReportSection
  busy: boolean
  onRedraft: (index: number, instruction: string) => void
}) {
  const [open, setOpen] = useState(false)
  const [text, setText] = useState('')
  if (!section) return null
  const add = (q: string) => setText((t) => (t.trim() ? `${t.trim().replace(/[.,;]$/, '')}, ${q.toLowerCase()}` : q))
  const content = (
    <div style={{ width: 340 }}>
      <div style={{ color: C.muted, fontSize: 13, marginBottom: 8 }}>Optional: tell the writer what to change. Numbers are checked again.</div>
      <Input.TextArea
        aria-label="What to change"
        value={text}
        onChange={(e) => setText(e.target.value)}
        maxLength={300}
        autoSize={{ minRows: 2, maxRows: 5 }}
        placeholder="e.g. Shorter, and lead with electricity"
      />
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', margin: '10px 0 12px' }}>
        {QUICK.map((q) => (
          <button
            key={q}
            type="button"
            onClick={() => add(q)}
            style={{
              fontFamily: 'inherit',
              fontSize: 12.5,
              color: C.soft,
              background: C.canvas,
              border: `1px solid ${C.lineSoft}`,
              borderRadius: 5,
              padding: '1px 8px',
              cursor: 'pointer',
            }}
          >
            {q}
          </button>
        ))}
      </div>
      <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
        <Button size="small" onClick={() => setOpen(false)}>
          Cancel
        </Button>
        <Button
          size="small"
          type="primary"
          loading={busy}
          onClick={() => {
            onRedraft(section.index, text)
            setOpen(false)
            setText('')
          }}
        >
          Redraft
        </Button>
      </div>
    </div>
  )
  return (
    <Popover
      open={open}
      onOpenChange={setOpen}
      trigger="click"
      placement="bottomRight"
      title={`Redraft “${section.index + 1} ${section.title}”`}
      content={content}
    >
      <Button loading={busy}>Redraft this section</Button>
    </Popover>
  )
}

export default function ReportDrawer({ datapointId, open, onClose }: { datapointId: number; open: boolean; onClose: () => void }) {
  const [state, setState] = useState<ReportState | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [chosen, setChosen] = useState(SUMMARY) // 写完先看摘要（没有摘要时显示第一节）
  const [modal, modalHolder] = Modal.useModal()
  const [toast, toastHolder] = message.useMessage()

  const load = useCallback(
    () =>
      getReport(datapointId)
        .then((s) => {
          setState(s)
          setError(null)
        })
        .catch((e: Error) => setError(e.message)),
    [datapointId],
  )

  useEffect(() => {
    if (open) void load()
  }, [open, load])

  // 后台在跑（planner / writer）：每隔一会儿看一次进度
  const status = state?.status
  useEffect(() => {
    if (!open || !status || !BUSY.includes(status)) return
    const t = setInterval(() => void load(), POLL_MS)
    return () => clearInterval(t)
  }, [open, status, load])

  const act = async (fn: () => Promise<ReportState>) => {
    setBusy(true)
    try {
      setState(await fn())
      setError(null)
      void load()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const discard = () =>
    void modal.confirm({
      title: 'Discard this draft?',
      content: 'The outline and the written sections are deleted. You can draft a new report afterwards.',
      okText: 'Discard',
      okButtonProps: { danger: true },
      cancelText: 'Cancel',
      onOk: () => act(() => discardReport(datapointId)),
    })

  const exportWord = async () => {
    try {
      const { blob, filename } = await downloadReport(datapointId)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = filename
      document.body.appendChild(a)
      a.click()
      a.remove()
      URL.revokeObjectURL(url)
    } catch (e) {
      toast.error((e as Error).message)
    }
  }

  const s = state
  const extra =
    s?.status === 'done' ? (
      <span style={{ display: 'flex', gap: 8 }}>
        {!(chosen === SUMMARY && s.summary) && (
          <EditorOnly>
            <RedraftButton
              section={s.sections.find((x) => x.index === Math.max(chosen, 0)) ?? s.sections[0]}
              busy={busy}
              onRedraft={(index, instruction) => void act(() => redraftSection(datapointId, index, instruction))}
            />
          </EditorOnly>
        )}
        <Button type="primary" onClick={() => void exportWord()} icon={<Icon name="upload" size={16} />}>
          Export Word
        </Button>
      </span>
    ) : null

  return (
    <Drawer open={open} onClose={onClose} size={860} title="Draft report" extra={extra} styles={{ body: { background: C.page } }}>
      {modalHolder}
      {toastHolder}
      <div style={{ color: C.soft, marginBottom: 14 }}>
        Drafted from this study's results. You approve the outline; every number is checked against the results.
      </div>
      {error && <Alert type="error" showIcon title={error} style={{ marginBottom: 14 }} />}
      {!s ? (
        <Spin />
      ) : (
        <>
          {s.status !== 'none' && <Steps status={s.status} />}
          {s.error && s.status !== 'none' && (
            <Alert type="warning" showIcon title={`The agents stopped: ${s.error}`} style={{ marginBottom: 14 }} />
          )}
          {s.status === 'none' && (
            <div style={{ background: C.surface, border: `1px solid ${C.line}`, borderRadius: 14, padding: '22px 24px' }}>
              <div style={{ fontWeight: 600, fontSize: 16 }}>Draft an LCA report from these results</div>
              <ol style={{ color: C.soft, lineHeight: 1.8, paddingLeft: 20, margin: '10px 0 16px' }}>
                <li>A planner agent proposes an outline from the study.</li>
                <li>You edit and approve it; nothing is written before that.</li>
                <li>One writer agent per section drafts the text from the study's data.</li>
                <li>A checker compares every number with the results and sends invented ones back once.</li>
              </ol>
              <EditorOnly>
                <Button type="primary" loading={busy} onClick={() => void act(() => startReport(datapointId))}>
                  Start drafting
                </Button>
              </EditorOnly>
            </div>
          )}
          {s.status === 'planning' && (
            <div style={{ background: C.surface, border: `1px solid ${C.line}`, borderRadius: 14, padding: 24, color: C.soft }}>
              <Spin size="small" style={{ marginRight: 10 }} /> The planner is reading the study…
            </div>
          )}
          {s.status === 'review' && (
            <OutlineEditor key={JSON.stringify(s.outline)} state={s} busy={busy} onApprove={(rows) => void act(() => approveOutline(datapointId, rows))} />
          )}
          {s.status === 'writing' && <Writing state={s} />}
          {s.status === 'stopped' && (
            <div style={{ background: C.surface, border: `1px solid ${C.line}`, borderRadius: 14, padding: '20px 24px' }}>
              <div style={{ fontWeight: 600 }}>The draft stopped halfway</div>
              <div style={{ color: C.soft, margin: '4px 0 14px' }}>
                Every finished step is saved. Continue from where it stopped; sections already written are kept.
              </div>
              <EditorOnly>
                <Button type="primary" loading={busy} onClick={() => void act(() => continueReport(datapointId))}>
                  Continue
                </Button>
              </EditorOnly>
            </div>
          )}
          {s.status === 'done' && <Draft sections={s.sections} summary={s.summary} chosen={chosen} onChoose={setChosen} />}
          {(s.status === 'review' || s.status === 'done' || s.status === 'stopped') && (
            <EditorOnly>
              <div style={{ marginTop: 14 }}>
                <Button type="text" size="small" onClick={discard} style={{ color: C.muted }}>
                  Discard draft
                </Button>
              </div>
            </EditorOnly>
          )}
        </>
      )}
    </Drawer>
  )
}
