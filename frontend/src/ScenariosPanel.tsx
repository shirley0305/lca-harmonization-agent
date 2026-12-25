import { useEffect, useMemo, useRef, useState } from 'react'
import { Alert, Button, Drawer, Dropdown, InputNumber, Popconfirm, Radio, Select, Spin, Typography } from 'antd'
import {
  ApiError,
  createScenario,
  deleteScenario,
  getScenarios,
  previewScenario,
  searchFactors,
  updateScenario,
  type Factor,
  type ResultFlow,
  type Scenario,
  type ScenarioCategoryResult,
  type ScenarioEvaluation,
  type ScenarioList,
  type ScenarioMeasure,
  type ScenarioMeasureResult,
} from './api'
import { formatNumber, signedPct } from './format'
import { C, FONT_DISPLAY, NUM } from './theme'
import { CalmNote, EditorOnly, Mono } from './ui'
import { useCanEdit } from './user'

// 减排情景（11 的 ⑦，12/25，照用户确认的效果图）：结果页的 Scenarios 标签。
// 左边存下的情景，右边 现在 → 做完措施后，每条措施一根条（省了多少），下面是措施表；
// Add measure 抽屉：改哪里（类别 / 几条活动）、怎么改（少用 X% / X% 换成另一个因子），保存前先预览。
// 计算全在后端（app/scenarios.py），这里只显示；研究里的数据不会被改。

interface Props {
  datapointId: number
  category: string // 现在选的指标代码
  shortName: string
  scale: { factor: number; unit: string } // kg 太大时整页改用 t
  flows: ResultFlow[] // 结果里的 flow（选“几条活动”用；只列算进结果的）
}

const SKIP_TEXT: Record<string, string> = { unit_mismatch: 'unit differs', no_value: 'no value for this category' }

function skippedText(m: ScenarioMeasureResult): string | null {
  const parts = Object.entries(m.skipped).map(([k, n]) => `${n} skipped: ${SKIP_TEXT[k] ?? k}`)
  return parts.length ? parts.join(', ') : null
}

function targetText(m: ScenarioMeasure, names: Record<string, string>): string {
  if (m.target.kind === 'category') return m.target.category
  const list = m.target.activity_ids.map((id) => names[id] ?? `activity ${id}`)
  return list.length > 2 ? `${list.slice(0, 2).join(', ')} and ${list.length - 2} more` : list.join(', ')
}

function changeText(m: ScenarioMeasure): string {
  const p = `${m.change.percent}%`
  return m.change.kind === 'reduce' ? `Use ${p} less` : `Switch ${p} to another factor`
}

// 瀑布条的短标签：“1 · Electricity −20%”
function shortLabel(m: ScenarioMeasure, i: number, ev: ScenarioEvaluation): string {
  const what = targetText(m, ev.activities)
  if (m.change.kind === 'reduce') return `${i + 1} · ${what} −${m.change.percent}%`
  const f = m.change.factor_id != null ? ev.factors[m.change.factor_id] : undefined
  return `${i + 1} · ${what} → ${f?.name ?? 'other factor'} (${m.change.percent}%)`
}

// 卡片窄（如 1100 宽的窗口）时情景列表放到上面、横着排，右边内容占满宽度（12/25 截图检查）
const LAYOUT_CSS = `
.sc-wrap { container-type: inline-size; }
.sc-grid { display: grid; grid-template-columns: minmax(190px, 240px) minmax(0, 1fr); border-top: 1px solid ${C.lineSoft}; }
.sc-list { border-right: 1px solid ${C.lineSoft}; padding: 14px 10px 14px 0; }
.sc-item { display: block; width: 100%; }
.sc-main { padding: 16px 0 4px 24px; min-width: 0; }
@container (max-width: 860px) {
  .sc-grid { grid-template-columns: minmax(0, 1fr); }
  .sc-list { border-right: 0; border-bottom: 1px solid ${C.lineSoft}; padding: 10px 0; display: flex; flex-wrap: wrap; gap: 4px; align-items: center; }
  .sc-item { width: auto; }
  .sc-note { display: none; }
  .sc-main { padding: 16px 0 4px 0; }
}
`

// 大数字后面的单位：和结果页顶部卡片一样浅、小（12/25 用户截图检查）
const unitStyle: React.CSSProperties = { fontFamily: 'inherit', fontSize: 14.5, fontWeight: 400, color: C.muted }

const ellipsis: React.CSSProperties = { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }

function Waterfall({ s, r, fmt }: { s: Scenario; r: ScenarioCategoryResult; fmt: (v: number) => string }) {
  const steps = r.measures.map((m, i) => {
    const from = r.baseline + r.measures.slice(0, i).reduce((a, x) => a + x.delta, 0)
    return { from, to: from + m.delta, delta: m.delta }
  })
  const max = Math.max(r.baseline, ...steps.map((x) => Math.max(x.from, x.to)), 1e-12)
  const pct = (v: number) => `${(Math.max(v, 0) / max) * 100}%`
  const row = (label: React.ReactNode, bar: React.ReactNode, value: string, key: string, strong = false) => (
    <div
      key={key}
      style={{ display: 'grid', gridTemplateColumns: 'minmax(120px, 38%) minmax(0, 1fr) 84px', gap: 14, alignItems: 'center', padding: '5px 0', fontSize: 13.5 }}
    >
      <span style={{ ...ellipsis, fontWeight: strong ? 600 : 400 }} title={typeof label === 'string' ? label : undefined}>
        {label}
      </span>
      <div style={{ position: 'relative', height: 16 }}>{bar}</div>
      <Mono style={{ textAlign: 'right', fontWeight: strong ? 600 : 400 }}>{value}</Mono>
    </div>
  )
  const block = (left: string, width: string, color: string) => (
    <div style={{ position: 'absolute', left, width, top: 0, bottom: 0, background: color, borderRadius: 4, minWidth: 2 }} />
  )
  return (
    <div style={{ margin: '6px 0 18px' }} aria-label="Saving by measure">
      {row('Now', block('0', pct(r.baseline), '#9FB4AA'), fmt(r.baseline), 'now')}
      {steps.map((x, i) =>
        row(
          shortLabel(s.measures[i], i, s),
          block(pct(Math.min(x.from, x.to)), pct(Math.abs(x.delta)), x.delta > 0 ? C.amber : C.leafPale),
          `${x.delta > 0 ? '+' : x.delta < 0 ? '−' : ''}${fmt(Math.abs(x.delta))}`,
          `m${i}`,
        ),
      )}
      {row('With these measures', block('0', pct(r.scenario), C.leaf), fmt(r.scenario), 'after', true)}
    </div>
  )
}

export default function ScenariosPanel({ datapointId, category, shortName, scale, flows }: Props) {
  const canEdit = useCanEdit()
  const [data, setData] = useState<ScenarioList | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [selected, setSelected] = useState<number | null>(null)
  const [adding, setAdding] = useState(false)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let active = true
    getScenarios(datapointId)
      .then((d) => {
        if (!active) return
        setData(d)
        setSelected((cur) => cur ?? d.scenarios[0]?.id ?? null)
      })
      .catch((e: unknown) => active && setError(e instanceof ApiError ? e.message : 'Could not load scenarios.'))
    return () => {
      active = false
    }
  }, [datapointId])

  const fmt = (v: number) => formatNumber(v * scale.factor)
  const counted = useMemo(() => flows.filter((f) => f.impacts[category] != null), [flows, category])

  if (error) return <Alert type="error" showIcon title={error} />
  if (!data) return <Spin />

  const scenario = data.scenarios.find((s) => s.id === selected) ?? null
  const resultOf = (s: Scenario) => s.results.find((r) => r.code === category)

  function replace(s: Scenario) {
    setData((d) => d && { ...d, scenarios: d.scenarios.map((x) => (x.id === s.id ? s : x)) })
  }
  async function run<T>(job: () => Promise<T>): Promise<T | null> {
    setBusy(true)
    setError(null)
    try {
      return await job()
    } catch (e: unknown) {
      setError(e instanceof ApiError ? e.message : 'Could not save the scenario.')
      return null
    } finally {
      setBusy(false)
    }
  }
  async function newScenario() {
    const s = await run(() => createScenario(datapointId, `Scenario ${data!.scenarios.length + 1}`))
    if (s) {
      setData((d) => d && { ...d, scenarios: [...d.scenarios, s] })
      setSelected(s.id)
    }
  }
  async function rename(s: Scenario, name: string) {
    const clean = name.trim()
    if (!clean || clean === s.name) return
    const out = await run(() => updateScenario(s.id, { name: clean }))
    if (out) replace(out)
  }
  async function saveMeasures(s: Scenario, measures: ScenarioMeasure[]) {
    const out = await run(() => updateScenario(s.id, { measures }))
    if (out) replace(out)
    return out != null
  }
  async function remove(s: Scenario) {
    const done = await run(async () => {
      await deleteScenario(s.id)
      return true
    })
    if (!done) return
    setData((d) => d && { ...d, scenarios: d.scenarios.filter((x) => x.id !== s.id) })
    setSelected(data!.scenarios.find((x) => x.id !== s.id)?.id ?? null)
  }

  if (counted.length === 0)
    return <CalmNote>Scenarios need results: accept factors in Match &amp; review first.</CalmNote>

  const r = scenario ? resultOf(scenario) : undefined
  return (
    <div>
      <Typography.Paragraph type="secondary" style={{ fontSize: 13, margin: '0 0 12px' }}>
        What if the company changed something? Try measures here; nothing in the study is changed.
      </Typography.Paragraph>
      <style>{LAYOUT_CSS}</style>
      <div className="sc-wrap">
      <div className="sc-grid">
        <div className="sc-list">
          {data.scenarios.map((s) => {
            const sr = resultOf(s)
            const on = s.id === selected
            return (
              <button
                key={s.id}
                type="button"
                className="sc-item"
                onClick={() => setSelected(s.id)}
                style={{
                  textAlign: 'left',
                  border: 0,
                  cursor: 'pointer',
                  padding: '10px 12px',
                  borderRadius: 10,
                  marginBottom: 4,
                  background: on ? C.leafTint : 'transparent',
                  color: on ? C.pine : C.ink,
                  font: 'inherit',
                }}
              >
                <div style={{ fontSize: 14, fontWeight: on ? 600 : 400 }}>{s.name}</div>
                <div style={{ fontSize: 12.5, color: C.muted, marginTop: 2, ...NUM }}>
                  {s.measures.length} {s.measures.length === 1 ? 'measure' : 'measures'}
                  {sr && sr.share != null && s.measures.length > 0 ? ` · ${signedPct(sr.share)}` : ''}
                </div>
              </button>
            )
          })}
          <EditorOnly>
            <Button type="link" onClick={newScenario} disabled={busy} style={{ padding: '4px 12px' }}>
              + New scenario
            </Button>
          </EditorOnly>
          <Typography.Paragraph className="sc-note" type="secondary" style={{ fontSize: 12.5, margin: '14px 12px 0' }}>
            Scenarios are saved with the study. Reviewers can look but not change them.
          </Typography.Paragraph>
        </div>

        <div className="sc-main">
          {!scenario || !r ? (
            <div style={{ color: C.soft, fontSize: 14, padding: '18px 0' }}>
              No scenario yet. {canEdit ? 'Press New scenario, then add measures such as using less electricity or switching vans to electric.' : ''}
            </div>
          ) : (
            <>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
                <Typography.Text
                  strong
                  style={{ fontSize: 17 }}
                  editable={canEdit ? { onChange: (v) => rename(scenario, v), maxLength: 100, tooltip: 'Edit name' } : false}
                >
                  {scenario.name}
                </Typography.Text>
                {canEdit && (
                  // 12/25 用户：确认框贴着右边 → 向左展开，右边和按钮对齐
                  <Popconfirm
                    title="Delete this scenario?"
                    okText="Delete"
                    placement="bottomRight"
                    onConfirm={() => remove(scenario)}
                  >
                    <Button type="text" size="small" style={{ color: C.muted }}>
                      Delete
                    </Button>
                  </Popconfirm>
                )}
              </div>
              <div style={{ display: 'flex', gap: 24, alignItems: 'flex-end', flexWrap: 'wrap', margin: '6px 0 14px' }}>
                <div>
                  <div style={{ fontSize: 13, color: C.muted }}>Now</div>
                  <div style={{ fontFamily: FONT_DISPLAY, fontSize: 30, fontWeight: 600, ...NUM }}>
                    {fmt(r.baseline)} <span style={unitStyle}>{scale.unit}</span>
                  </div>
                </div>
                <div style={{ fontSize: 22, color: C.faint, paddingBottom: 6 }}>→</div>
                <div>
                  <div style={{ fontSize: 13, color: C.muted }}>With these measures</div>
                  <div style={{ fontFamily: FONT_DISPLAY, fontSize: 30, fontWeight: 600, ...NUM }}>
                    {fmt(r.scenario)} <span style={unitStyle}>{scale.unit}</span>
                  </div>
                </div>
                <div style={{ paddingBottom: 8, color: r.change > 0 ? C.amber : C.leaf, fontWeight: 600, ...NUM }}>
                  {r.change === 0
                    ? 'No change yet'
                    : `${r.change > 0 ? '+' : '−'}${fmt(Math.abs(r.change))}${r.share != null ? ` (${signedPct(r.share)})` : ''}`}
                </div>
              </div>
              {scenario.measures.length > 0 && <Waterfall s={scenario} r={r} fmt={fmt} />}
              {scenario.measures.length > 0 && (
                <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
                  <thead>
                    <tr style={{ background: C.canvas, color: C.muted, fontSize: 13, textAlign: 'left' }}>
                      {['#', 'Measure', 'Applies to', 'Flows', 'Change', ''].map((h, i) => (
                        <th
                          key={h || i}
                          style={{ fontWeight: 500, padding: '9px 10px', borderBottom: `1px solid ${C.line}`, textAlign: i >= 3 && i <= 4 ? 'right' : 'left' }}
                        >
                          {h}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {scenario.measures.map((m, i) => {
                      const mr = r.measures[i]
                      const f = m.change.factor_id != null ? scenario.factors[m.change.factor_id] : undefined
                      const skipped = mr && skippedText(mr)
                      const cell: React.CSSProperties = { padding: '10px', borderBottom: `1px solid ${C.lineSoft}`, verticalAlign: 'top' }
                      return (
                        <tr key={i}>
                          <td style={{ ...cell, width: 30, color: C.muted }}>{i + 1}</td>
                          <td style={cell}>
                            {changeText(m)}
                            {f && <div style={{ fontSize: 13, color: C.muted }}>→ {f.name}{f.geography ? ` · ${f.geography}` : ''}</div>}
                          </td>
                          <td style={cell}>
                            {targetText(m, scenario.activities)}
                            {skipped && <div style={{ fontSize: 13, color: C.amber }}>{skipped}</div>}
                          </td>
                          <td style={{ ...cell, textAlign: 'right', width: 64, ...NUM }}>{mr?.flows ?? 0}</td>
                          <td style={{ ...cell, textAlign: 'right', width: 110, ...NUM }}>
                            {mr ? `${mr.delta > 0 ? '+' : mr.delta < 0 ? '−' : ''}${fmt(Math.abs(mr.delta))}` : '–'}
                          </td>
                          <td style={{ ...cell, width: 40 }}>
                            {canEdit && (
                              <Dropdown
                                trigger={['click']}
                                menu={{
                                  items: [
                                    ...(i > 0 ? [{ key: 'up', label: 'Move up' }] : []),
                                    { key: 'remove', label: 'Remove', danger: true },
                                  ],
                                  onClick: ({ key }) => {
                                    const next = [...scenario.measures]
                                    if (key === 'remove') next.splice(i, 1)
                                    else [next[i - 1], next[i]] = [next[i], next[i - 1]]
                                    void saveMeasures(scenario, next)
                                  },
                                }}
                              >
                                <Button
                                  type="text"
                                  size="small"
                                  aria-label={`Measure ${i + 1} options`}
                                  style={{ color: C.muted, marginTop: -2 }}
                                >
                                  ⋯
                                </Button>
                              </Dropdown>
                            )}
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              )}
              <EditorOnly>
                <Button type="link" onClick={() => setAdding(true)} disabled={busy} style={{ padding: '10px 0 0' }}>
                  + Add measure
                </Button>
              </EditorOnly>
              <Typography.Paragraph type="secondary" style={{ fontSize: 13, margin: '8px 0 0' }}>
                Measures apply in order, each to what the earlier ones left. Only flows counted in the results change;
                skipped flows are listed under each measure. Ask can answer “what if” questions with the same calculation.
                Showing {shortName}.
              </Typography.Paragraph>
            </>
          )}
        </div>
      </div>
      </div>
      {adding && scenario && (
        <AddMeasureDrawer
          datapointId={datapointId}
          scenario={scenario}
          category={category}
          targets={data.targets}
          flows={counted}
          fmt={fmt}
          unit={scale.unit}
          onClose={() => setAdding(false)}
          onSave={(m) => saveMeasures(scenario, [...scenario.measures, m])}
        />
      )}
    </div>
  )
}

function AddMeasureDrawer({
  datapointId,
  scenario,
  category,
  targets,
  flows,
  fmt,
  unit,
  onClose,
  onSave,
}: {
  datapointId: number
  scenario: Scenario
  category: string
  targets: { category: string; flows: number }[]
  flows: ResultFlow[]
  fmt: (v: number) => string
  unit: string
  onClose: () => void
  onSave: (m: ScenarioMeasure) => Promise<boolean>
}) {
  const [kind, setKind] = useState<'category' | 'activities'>('category')
  const [cat, setCat] = useState<string | null>(null)
  const [ids, setIds] = useState<number[]>([])
  const [change, setChange] = useState<'reduce' | 'switch'>('reduce')
  const [percent, setPercent] = useState<number | null>(20)
  const [factor, setFactor] = useState<Factor | null>(null)
  const [options, setOptions] = useState<Factor[]>([])
  const [searching, setSearching] = useState(false)
  const [preview, setPreview] = useState<ScenarioEvaluation | null>(null)
  const [previewError, setPreviewError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const timer = useRef<number | undefined>(undefined)

  const measure: ScenarioMeasure | null = useMemo(() => {
    const target = kind === 'category' ? (cat ? { kind, category: cat } : null) : ids.length ? { kind, activity_ids: ids } : null
    if (!target || !percent || percent <= 0 || percent > 100) return null
    if (change === 'switch' && !factor) return null
    return { target, change: { kind: change, percent, factor_id: change === 'switch' ? factor!.id : null } } as ScenarioMeasure
  }, [kind, cat, ids, change, percent, factor])

  useEffect(() => {
    if (!measure) return
    let active = true
    const t = window.setTimeout(() => {
      previewScenario(datapointId, [...scenario.measures, measure])
        .then((p) => active && (setPreview(p), setPreviewError(null)))
        .catch((e: unknown) => active && setPreviewError(e instanceof ApiError ? e.message : 'Could not preview.'))
    }, 250)
    return () => {
      active = false
      window.clearTimeout(t)
    }
  }, [datapointId, scenario.measures, measure])

  function search(q: string) {
    window.clearTimeout(timer.current)
    if (q.trim().length < 2) return
    timer.current = window.setTimeout(() => {
      setSearching(true)
      searchFactors(q)
        .then(setOptions)
        .catch(() => setOptions([]))
        .finally(() => setSearching(false))
    }, 300)
  }

  const before = scenario.results.find((r) => r.code === category)
  const after = measure ? preview?.results.find((r) => r.code === category) : undefined
  const last = after?.measures[after.measures.length - 1]
  const targetNow = useMemo(() => {
    const hit = flows.filter((f) =>
      kind === 'activities' ? ids.includes(f.activity_id) : cat && (f.category === cat || (!cat.includes(' (') && f.category?.split(' (')[0] === cat)),
    )
    return { n: hit.length, value: hit.reduce((a, f) => a + (f.impacts[category] ?? 0), 0) }
  }, [flows, kind, ids, cat, category])

  async function save() {
    if (!measure) return
    setSaving(true)
    const ok = await onSave(measure)
    setSaving(false)
    if (ok) onClose()
  }

  const label = { fontSize: 13, color: C.muted, marginBottom: 6 }
  return (
    <Drawer
      open
      onClose={onClose}
      size={460}
      title="Add measure"
      // 12/25 用户：按钮离底边太近 → 底部多留一点空（和两侧对齐）
      styles={{ footer: { padding: '16px 24px 28px' } }}
      footer={
        <div style={{ display: 'flex', gap: 10, justifyContent: 'flex-end' }}>
          <Button onClick={onClose}>Cancel</Button>
          <Button type="primary" disabled={!measure || !!previewError} loading={saving} onClick={save}>
            Add measure
          </Button>
        </div>
      }
    >
      <div style={{ marginBottom: 18 }}>
        <div style={label}>Applies to</div>
        <Radio.Group value={kind} onChange={(e) => setKind(e.target.value)}>
          <Radio value="category">A category</Radio>
          <Radio value="activities">Single activities</Radio>
        </Radio.Group>
        <div style={{ marginTop: 8 }}>
          {kind === 'category' ? (
            <Select
              aria-label="Category"
              style={{ width: '100%' }}
              placeholder="Choose a category"
              showSearch
              optionFilterProp="label"
              value={cat}
              onChange={setCat}
              options={targets.map((t) => ({ value: t.category, label: `${t.category} · ${t.flows} ${t.flows === 1 ? 'flow' : 'flows'}` }))}
            />
          ) : (
            <Select
              aria-label="Activities"
              mode="multiple"
              style={{ width: '100%' }}
              placeholder="Search the counted activities"
              value={ids}
              onChange={setIds}
              optionFilterProp="label"
              options={flows.map((f) => ({ value: f.activity_id, label: f.name }))}
            />
          )}
        </div>
        {targetNow.n > 0 && (
          <div style={{ fontSize: 13, color: C.muted, marginTop: 6, ...NUM }}>
            {targetNow.n} {targetNow.n === 1 ? 'flow' : 'flows'}, {fmt(targetNow.value)} {unit} now
          </div>
        )}
      </div>
      <div style={{ marginBottom: 18 }}>
        <div style={label}>Change</div>
        <Radio.Group value={change} onChange={(e) => setChange(e.target.value)}>
          <Radio value="reduce">Use less</Radio>
          <Radio value="switch">Switch to another factor</Radio>
        </Radio.Group>
      </div>
      {change === 'switch' && (
        <div style={{ marginBottom: 18 }}>
          <div style={label}>New factor</div>
          <Select
            aria-label="New factor"
            showSearch={{ filterOption: false, onSearch: search }}
            style={{ width: '100%' }}
            placeholder="Search the factor library…"
            value={factor?.id ?? null}
            onChange={(id) => setFactor(options.find((o) => o.id === id) ?? null)}
            notFoundContent={searching ? <Spin size="small" /> : 'Type at least two letters'}
            options={options.map((o) => ({
              value: o.id,
              label: `${o.name} · ${o.unit}${o.geography ? ` · ${o.geography}` : ''} · ${o.source}`,
            }))}
          />
        </div>
      )}
      <div style={{ marginBottom: 18 }}>
        <div style={label}>{change === 'reduce' ? 'Use less by' : 'Share switched'}</div>
        <InputNumber aria-label="Percent" min={1} max={100} value={percent} onChange={setPercent} suffix="%" style={{ width: 130 }} />
      </div>
      <div style={{ background: C.canvas, borderRadius: 12, padding: '12px 14px', fontSize: 13.5, lineHeight: 1.55 }}>
        <b>Preview</b>
        <br />
        {previewError ? (
          <span style={{ color: C.red }}>{previewError}</span>
        ) : !measure ? (
          <span style={{ color: C.muted }}>Choose what to change to see the effect.</span>
        ) : !after || !last || !before ? (
          <Spin size="small" />
        ) : (
          <span style={NUM}>
            {last.flows} {last.flows === 1 ? 'flow' : 'flows'}
            {skippedText(last) ? ` (${skippedText(last)})` : ''}.<br />
            Total {fmt(before.scenario)} → {fmt(after.scenario)} {unit} (
            <span style={{ color: last.delta > 0 ? C.amber : C.leaf, fontWeight: 600 }}>
              {last.delta > 0 ? '+' : last.delta < 0 ? '−' : '±'}
              {fmt(Math.abs(last.delta))}
              {before.scenario ? `, ${signedPct(last.delta / before.scenario)}` : ''}
            </span>
            ).
          </span>
        )}
      </div>
    </Drawer>
  )
}
