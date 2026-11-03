import { useState } from 'react'
import { Alert, Button, Drawer, Input, Segmented, Tooltip, Typography } from 'antd'
import {
  ApiError,
  setDataQuality,
  type ActivityQuality,
  type DqrDimension,
  type DqrRating,
} from './api'
import { DQR_NAMES } from './format'
import { C } from './theme'
import { Mono } from './ui'

// 数据质量（S1，FR-17）的分数小格和修改抽屉（11/3 起表格并进结果页的 Reliability 标签，见 ReliabilityPanel）：
// 每个维度一个分（4–5 用琥珀色，研究员改过的旁边一个绿色小点）；
// 点一条 flow 打开抽屉：每个维度一行，选 1–5，下面是规则的建议和理由；改了分必须写理由，可以一键回到建议。

const QUESTIONS: Record<DqrDimension, string> = {
  technological: 'Does the factor match the technology used?',
  temporal: 'How close is the data to the study year?',
  geographical: "Does the data come from the study's location?",
  completeness: 'Are all relevant parts included?',
  reliability: 'How was the activity data obtained?',
}
const pct = (x: number) => `${(Math.round(x * 1000) / 10).toFixed(1)}%`
const MIN_REASON = 3 // 和后端一致：改分必须写理由


export function ScoreCell({ r }: { r: DqrRating }) {
  if (r.score === null) return <span style={{ color: C.faint }}>—</span>
  return (
    <Tooltip title={r.by === 'researcher' ? `Edited: ${r.reason}` : r.reason}>
      {/* 表格里的数字统一用等宽字体（和热点、贡献、Raw data 表一样，10/28） */}
      {/* 1–3 浅灰，4–5 琥珀色加粗：一眼只看到需要注意的分（11/3） */}
      <span style={{ color: r.score >= 4 ? C.amber : C.faint, fontWeight: r.score >= 4 ? 600 : undefined }}>
        <Mono>{r.score}</Mono>
        {r.by === 'researcher' && (
          <span
            aria-label="edited"
            style={{ display: 'inline-block', width: 6, height: 6, borderRadius: '50%', background: C.leaf, marginLeft: 4, verticalAlign: 'middle' }}
          />
        )}
      </span>
    </Tooltip>
  )
}

// 抽屉里一个维度的草稿：edited = 用研究员的分（要写理由）；否则用规则建议
interface Draft {
  score: number | null
  reason: string
  edited: boolean
}

export function QualityDrawer({
  flow,
  dims,
  shortName,
  onClose,
  onSaved,
}: {
  flow: ActivityQuality
  dims: DqrDimension[]
  shortName: string
  onClose: () => void
  onSaved: () => void
}) {
  // 打开时按现在的分建草稿（父组件用 key 让每条 flow 重新建一次）
  const [draft, setDraft] = useState<Record<string, Draft>>(() =>
    Object.fromEntries(
      dims.map((d) => {
        const r = flow.ratings[d]
        return [d, { score: r.score, reason: r.by === 'researcher' ? r.reason : '', edited: r.by === 'researcher' }]
      }),
    ),
  )
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const pick = (d: DqrDimension, score: number) => {
    const r = flow.ratings[d]
    setDraft((old) => {
      const cur = old[d]
      // 选回规则建议的分、又没写理由 → 当作没改
      const back = score === r.suggested_score && !cur.reason.trim()
      return { ...old, [d]: { ...cur, score, edited: !back } }
    })
  }
  const backToSuggestion = (d: DqrDimension) =>
    setDraft((old) => ({ ...old, [d]: { score: flow.ratings[d].suggested_score, reason: '', edited: false } }))

  // 要发给后端的改动：改了的维度发 {score, reason}；原来改过、现在回到建议的发 null
  const changes: Partial<Record<DqrDimension, { score: number; reason: string } | null>> = {}
  for (const d of dims) {
    const r = flow.ratings[d]
    const x = draft[d]
    if (!x) continue
    if (x.edited && x.score !== null) {
      if (r.by !== 'researcher' || r.score !== x.score || r.reason !== x.reason.trim()) {
        changes[d] = { score: x.score, reason: x.reason.trim() }
      }
    } else if (r.by === 'researcher') {
      changes[d] = null
    }
  }
  const missingReason = dims.some((d) => draft[d]?.edited && (draft[d].reason.trim().length < MIN_REASON))
  const nothing = Object.keys(changes).length === 0

  const save = async () => {
    setSaving(true)
    setError(null)
    try {
      await setDataQuality(flow.activity_id, changes)
      onSaved()
    } catch (e: unknown) {
      setError(e instanceof ApiError ? e.message : 'Could not save the ratings.')
    } finally {
      setSaving(false)
    }
  }

  const factor = flow.factor ? [flow.factor, flow.factor_geography].filter(Boolean).join(' · ') : 'no factor chosen yet'
  return (
    <Drawer
      open
      onClose={onClose}
      size={560}
      title={
        <div>
          <div>{flow.name}</div>
          <div style={{ fontSize: 13, fontWeight: 400, color: C.muted, marginTop: 4, lineHeight: 1.5 }}>
            {[flow.stage, flow.share !== null ? `${pct(flow.share)} of ${shortName}` : null].filter(Boolean).join(' · ')}
            <br />
            Factor: {factor}
          </div>
        </div>
      }
      footer={
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
          <Button onClick={onClose}>Cancel</Button>
          <Button type="primary" onClick={save} loading={saving} disabled={nothing || missingReason}>
            Save
          </Button>
        </div>
      }
      destroyOnHidden
    >
      {error && <Alert type="error" showIcon title={error} style={{ marginBottom: 12 }} />}
      {dims.map((d) => {
        const r = flow.ratings[d]
        const x = draft[d]
        if (!x) return null
        const suggestion = `Suggested ${r.suggested_score ?? '—'} · ${r.suggested_reason}`
        return (
          <div key={d} style={{ padding: '14px 0', borderBottom: `1px solid ${C.lineSoft}` }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
              <div>
                <div style={{ fontWeight: 600, fontSize: 14.5 }}>
                  {DQR_NAMES[d]}
                  {x.edited && (
                    <span style={{ fontSize: 12, fontWeight: 500, color: C.leaf, background: C.leafTint, borderRadius: 6, padding: '2px 7px', marginLeft: 8 }}>
                      Edited
                    </span>
                  )}
                </div>
                <div style={{ fontSize: 12.5, color: C.muted, marginTop: 2 }}>{QUESTIONS[d]}</div>
              </div>
              <Segmented<number>
                aria-label={DQR_NAMES[d]}
                value={x.score ?? undefined}
                onChange={(v) => pick(d, v)}
                options={[1, 2, 3, 4, 5].map((n) => ({ value: n, label: String(n) }))}
              />
            </div>
            {x.edited ? (
              <>
                <Input.TextArea
                  aria-label={`Reason for ${DQR_NAMES[d]}`}
                  value={x.reason}
                  onChange={(e) => {
                    const reason = e.target.value
                    setDraft((old) => ({ ...old, [d]: { ...old[d], reason } }))
                  }}
                  placeholder="Why this score? (required)"
                  autoSize={{ minRows: 2, maxRows: 4 }}
                  maxLength={500}
                  style={{ marginTop: 10 }}
                />
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 16, marginTop: 8, fontSize: 13 }}>
                  <span style={{ color: C.muted }}>{suggestion}</span>
                  <Typography.Link onClick={() => backToSuggestion(d)} style={{ whiteSpace: 'nowrap', fontSize: 13 }}>
                    Use suggestion
                  </Typography.Link>
                </div>
              </>
            ) : (
              <div style={{ fontSize: 13, color: C.soft, marginTop: 10, background: C.canvas, borderRadius: 8, padding: '8px 10px' }}>
                <span style={{ color: C.muted }}>Suggested {r.suggested_score ?? '—'} · </span>
                {r.suggested_reason}
              </div>
            )}
          </div>
        )
      })}
    </Drawer>
  )
}
