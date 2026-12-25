import { useEffect, useState } from 'react'
import { Alert, Spin } from 'antd'
import {
  getAiEvaluation,
  getUsage,
  type AiEvaluation,
  type Badcases,
  type Calibration,
  type Harmonization,
  type IndustryTransfer,
  type MemoryGeneralization,
  type ReportEvaluation,
  type RunCosts,
  type Usage,
} from './api'
import { C, CARD, FONT_DISPLAY, FONT_MONO, NUM, SHADES } from './theme'
import { CHECK_CONFIDENCE, LOW_CONFIDENCE } from './format'
import { Bar, Card, PageHeader } from './ui'
import FeedbackCard from './FeedbackCard'

// Library → AI evaluation（12/20，11 号计划第 ③ 项）：Agent 的建议能信到什么程度——给研究员决定“哪些要细看”。
// 数字全部来自评估脚本写的 docs/evaluation/*.json（GET /ai-evaluation），讲的是 Agent 本身，不是某一份研究。
// 每张卡片同一个结构：问题当标题 → 怎么测的 → 图或表 → “What it means”（由数据算出来，重跑评估后文字跟着变）。
// 某项还没测 → 那张卡片说“Not measured yet”和要跑的命令，不显示假数字。

const pct = (x: number | null | undefined, digits = 0) => (x == null ? '–' : `${(x * 100).toFixed(digits)}%`)
const band = (lo: number, hi: number) => (lo <= 0 ? `< ${hi.toFixed(1)}` : hi >= 1 ? `≥ ${lo.toFixed(2)}` : `${lo}–${hi}`)
const MIN_GROUP = 30 // 按单位的准确率：少于 30 条的组波动太大，不列
const UNIT_LABELS: Record<string, string> = {
  energy: 'Energy (kWh, MJ)',
  mass: 'Weight (kg)',
  count: 'Count (unit, piece)',
  transport: 'Transport (km)',
  time: 'Time (h)',
  money: 'Money (USD, SGD)',
  volume_or_length: 'Volume or length',
  missing_or_unclear: 'Unit missing or unclear',
}
// 版面：页面宽时 4 个指标一行、卡片两张一行；窄时 2 个一行、卡片一张一行。
// 12/23 用户：东西太多 → 8 张卡并成 5 张（脏表格并进关键数字；“错在哪一步”“哪类要细看”合成一张）
const LAYOUT_CSS = `
.ai-eval { container-type: inline-size; display: grid; gap: 16px; }
.ai-eval .kpis { display: grid; gap: 16px; grid-template-columns: repeat(4, 1fr); }
.ai-eval .pair { display: grid; gap: 16px; grid-template-columns: repeat(2, 1fr); }
.ai-eval .two-col { display: grid; gap: 24px; grid-template-columns: repeat(2, minmax(0, 1fr)); }
@container (max-width: 1000px) {
  .ai-eval .kpis { grid-template-columns: repeat(2, 1fr); }
  .ai-eval .pair { grid-template-columns: 1fr; }
}
@container (max-width: 1300px) {
  .ai-eval .pair .two-col { grid-template-columns: 1fr; }
}
`
// 评估脚本用的模型标签 → 给人看的名字
const MODEL_LABELS: Record<string, string> = { deepseek: 'DeepSeek', openai: 'OpenAI', qwen: 'Qwen' }
const INDUSTRY_LABELS: Record<string, string> = { cleaning: 'Cleaning', security: 'Security', professional: 'Professional services' }

export default function AiEvaluationPage() {
  const [data, setData] = useState<AiEvaluation | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [usage, setUsage] = useState<Usage | null>(null)
  useEffect(() => {
    // 使用指标另取：取不到只少一张卡片，不影响整页
    getUsage()
      .then(setUsage)
      .catch(() => setUsage(null))
    getAiEvaluation()
      .then(setData)
      .catch((e: Error) => setError(e.message))
  }, [])

  const measured = data?.calibration?.date ?? data?.badcases?.date
  return (
    <>
      <PageHeader
        title="AI evaluation"
        subtitle={
          <>
            How far the agent's suggestions can be trusted, measured against an LCA expert's own choices on{' '}
            {data?.badcases?.activities ?? 'real'} activities from cleaning, security and professional-services contracts. It
            describes the agent, not this study.
            {data?.model && (
              <span style={{ display: 'block', marginTop: 4, color: C.muted, fontSize: 13.5 }}>
                Model {MODEL_LABELS[data.model] ?? data.model}
                {measured && <> · measured {measured}</>} · the numbers change only when the evaluation is run again
              </span>
            )}
          </>
        }
      />
      {error && <Alert type="error" showIcon title={error} style={{ marginBottom: 16 }} />}
      {!data && !error && <Spin />}
      {data && <Body data={data} usage={usage} />}
    </>
  )
}

function Body({ data, usage }: { data: AiEvaluation; usage: Usage | null }) {
  const { calibration, badcases, harmonization, run_costs, memory, report } = data
  return (
    <div className="ai-eval">
      <style>{LAYOUT_CSS}</style>
      <Headline calibration={calibration} badcases={badcases} harmonization={harmonization} runCosts={run_costs} />
      <div className="pair">
        <ConfidenceCard calibration={calibration} />
        <ErrorsCard badcases={badcases} />
      </div>
      <div className="pair">
        <LearningCard memory={memory} />
        <ReportCard report={report ?? null} />
      </div>
      {usage && <UsageCard usage={usage} />}
      {/* 12/25 问答回答的 👍 / 👎 → 测试集（现算，同 Live 卡片） */}
      <FeedbackCard />
      <p style={{ color: C.faint, fontSize: 12.5, margin: '4px 2px 0', lineHeight: 1.5 }}>
        Apart from the Live cards, from the evaluation scripts in the repository (results in docs/evaluation). Some ranking rules were written after
        seeing the same expert data, so accuracy may be optimistic; groups with few activities move a lot when one answer
        changes.
      </p>
    </div>
  )
}

// ---------- 四个关键数字 ----------

function Headline({
  calibration,
  badcases,
  harmonization,
  runCosts,
}: {
  calibration: Calibration | null
  badcases: Badcases | null
  harmonization: Harmonization | null
  runCosts: RunCosts | null
}) {
  // Top-3 = 第 1 名对 + “前 3 里但不是第 1” 的；由错题归因算（同一次评估）
  const top3 = badcases
    ? (badcases.activities - badcases.wrong_top1 + badcases.causes.near_miss.n) / badcases.activities
    : null
  const confident = calibration?.thresholds.find((t) => t.threshold === 0.9)
  const est = runCosts?.estimate_for_70_activities
  const items = [
    {
      label: 'First suggestion matches the expert',
      value: pct(calibration?.top1_accuracy),
      note: top3 != null ? `${pct(top3)} within the top 3` : undefined,
    },
    {
      label: 'Suggestions with confidence ≥ 0.9 that match',
      value: pct(confident?.accuracy, 1),
      note: confident ? `${pct(confident.share)} of all suggestions` : undefined,
    },
    {
      label: 'Spreadsheet columns read wrongly without a warning',
      value: harmonization ? String(Math.round(harmonization.columns.wrong_and_not_flagged * harmonization.columns.total)) : '–',
      note: harmonization
        ? `in ${harmonization.tables} messy test tables; check the ~${Math.round(harmonization.columns_to_check_per_table)} flagged per table`
        : undefined,
    },
    {
      label: 'Agent time for a 70-activity contract',
      value: est ? `~${Math.max(1, Math.round(est.seconds / 60))} min` : '–',
      note: est ? 'classify + match, measured on the demo contract' : undefined,
    },
  ]
  return (
    <div className="kpis">
      {items.map((k) => (
        <section key={k.label} aria-label={k.label} style={{ ...CARD, padding: '18px 22px' }}>
          <div style={{ fontSize: 13.5, color: C.muted, lineHeight: 1.4, minHeight: 38 }}>{k.label}</div>
          <div style={{ fontFamily: FONT_DISPLAY, fontSize: 32, fontWeight: 600, color: C.ink, margin: '6px 0 2px', ...NUM }}>
            {k.value}
          </div>
          {k.note && <div style={{ fontSize: 13, color: C.soft }}>{k.note}</div>}
        </section>
      ))}
    </div>
  )
}

// ---------- 卡片的共同结构 ----------

function Section({
  title,
  how,
  meaning,
  children,
}: {
  title: string
  how: React.ReactNode
  meaning?: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <Card title={title} padding="6px 24px 20px" ariaLabel={title}>
      <p style={{ margin: '0 0 14px', color: C.muted, fontSize: 13.5, lineHeight: 1.45 }}>{how}</p>
      {children}
      {meaning && (
        <div style={{ marginTop: 14, paddingTop: 12, borderTop: `1px solid ${C.lineSoft}`, fontSize: 14, color: C.soft, lineHeight: 1.5 }}>
          <span style={{ fontWeight: 600, color: C.ink }}>What it means: </span>
          {meaning}
        </div>
      )}
    </Card>
  )
}

function NotMeasured({ command }: { command: string }) {
  return (
    <div style={{ background: C.canvas, borderRadius: 12, padding: 14, fontSize: 13.5, color: C.soft, lineHeight: 1.6 }}>
      <span style={{ color: C.amber }}>● Not measured yet.</span> It appears here once this has been run:
      <code style={{ display: 'block', marginTop: 6, fontFamily: FONT_MONO, fontSize: 12.5 }}>{command}</code>
    </div>
  )
}

const OVERCONFIDENT = 0.2 // 实际准确率比声称的低 20 个点以上 = 过于自信（图里用琥珀色）

// ---------- 置信度可信吗 ----------

function ConfidenceCard({ calibration }: { calibration: Calibration | null }) {
  const title = 'Can the confidence be trusted?'
  const how = 'For each confidence band: what the agent claimed, and how often its first suggestion was actually right.'
  if (!calibration) {
    return (
      <Section title={title} how={how}>
        <NotMeasured command="uv run scripts/evaluate_calibration.py" />
      </Section>
    )
  }
  const over = calibration.bins.filter((b) => b.mean_confidence - b.accuracy >= OVERCONFIDENT)
  const t = calibration.lowest_threshold_meeting_target
  const atT = calibration.thresholds.find((x) => x.threshold === 0.9)
  const meaning = (
    <>
      {atT?.accuracy != null && (
        <>
          At 0.9 and above, {pct(atT.accuracy, 1)} of suggestions match the expert
          {/* 12/21：和 Match & review 的三档一致 */}
          {t != null && t <= 0.9 ? ' – Match & review lists them under Quick confirm' : ''}.{' '}
        </>
      )}
      {over.length > 0 && (
        <>
          Between {over[0].range[0]} and {over[over.length - 1].range[1]} the agent is overconfident (claims about{' '}
          {pct(avg(over.map((b) => b.mean_confidence)))}, right about {pct(avg(over.map((b) => b.accuracy)))}): Match & review
          puts these under Careful review.
        </>
      )}
    </>
  )
  return (
    <Section title={title} how={how} meaning={meaning}>
      <CalibrationChart calibration={calibration} />
    </Section>
  )
}

const avg = (xs: number[]) => xs.reduce((a, b) => a + b, 0) / xs.length

function CalibrationChart({ calibration }: { calibration: Calibration }) {
  const bins = calibration.bins
  const W = 520
  const H = 220
  const left = 40
  const base = 180
  const top = 20
  const slot = (W - left) / bins.length
  const y = (v: number) => base - v * (base - top)
  return (
    <figure style={{ margin: 0 }}>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" style={{ maxWidth: 600, display: 'block' }} role="img" aria-label="Claimed and actual accuracy by confidence band">
        {[0, 0.5, 1].map((v) => (
          <g key={v}>
            <line x1={left} x2={W} y1={y(v)} y2={y(v)} stroke={v === 0 ? C.line : C.lineSoft} />
            <text x={left - 6} y={y(v) + 4} textAnchor="end" fontSize={11} fill={C.muted}>
              {v * 100}%
            </text>
          </g>
        ))}
        {bins.map((b, i) => {
          const x = left + i * slot + slot / 2
          const overconfident = b.mean_confidence - b.accuracy >= OVERCONFIDENT
          return (
            <g key={b.range.join('-')}>
              <title>{`${band(b.range[0], b.range[1])}: claimed ${pct(b.mean_confidence)}, right ${pct(b.accuracy)} of ${b.n} (95% CI ${pct(b.ci95[0])}–${pct(b.ci95[1])})`}</title>
              <rect x={x - 25} y={y(b.mean_confidence)} width={24} height={base - y(b.mean_confidence)} rx={3} fill={SHADES[3]} />
              <rect
                x={x + 1}
                y={y(b.accuracy)}
                width={24}
                height={base - y(b.accuracy)}
                rx={3}
                fill={overconfident ? C.amber : SHADES[0]}
                opacity={overconfident ? 0.75 : 1}
              />
              <text x={x} y={base + 16} textAnchor="middle" fontSize={11} fill={C.soft}>
                {band(b.range[0], b.range[1])}
              </text>
              <text x={x} y={base + 30} textAnchor="middle" fontSize={10.5} fill={C.muted}>
                {b.n}
              </text>
            </g>
          )
        })}
      </svg>
      <Legend
        items={[
          [SHADES[3], 'claimed'],
          [SHADES[0], 'actually right'],
          [C.amber, 'overconfident'],
        ]}
        note="small numbers = suggestions in the band"
      />
    </figure>
  )
}

function Legend({ items, note }: { items: [string, string][]; note?: string }) {
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px 16px', fontSize: 12.5, color: C.soft, marginTop: 6 }}>
      {items.map(([color, label]) => (
        <span key={label} style={{ whiteSpace: 'nowrap' }}>
          <span style={{ display: 'inline-block', width: 10, height: 10, borderRadius: 3, background: color, marginRight: 6, verticalAlign: -1 }} />
          {label}
        </span>
      ))}
      {note && <span style={{ marginLeft: 'auto', color: C.faint }}>{note}</span>}
    </div>
  )
}

// ---------- 错在哪一步 ----------

const CAUSES: { key: keyof Badcases['causes']; label: string; color: string }[] = [
  { key: 'retrieval_miss', label: "Expert's factor never found by the search", color: C.leafPale },
  { key: 'ranked_out', label: 'Found, but not ranked in the top 3', color: SHADES[1] },
  { key: 'near_miss', label: 'In the top 3, not first – one click to fix', color: SHADES[3] },
  { key: 'declined', label: 'Said no suitable factor exists', color: C.lineSoft },
]

// 12/23 合并：“错在哪一步”和“哪类活动要细看”回答的是同一个问题——它在哪里会出错 → 一张卡片两栏
function ErrorsCard({ badcases }: { badcases: Badcases | null }) {
  const title = 'Where does it go wrong?'
  if (!badcases) {
    return (
      <Section title={title} how="First suggestions that differ from the expert: by the step where they went wrong, and by the kind of unit.">
        <NotMeasured command="uv run scripts/analyze_badcases.py" />
      </Section>
    )
  }
  const hard = badcases.hard_for_all_models
  const near = badcases.causes.near_miss
  const units = Object.entries(badcases.by_unit)
    .filter(([, g]) => g.activities >= MIN_GROUP && g.top1_accuracy != null)
    .sort((a, b) => (b[1].top1_accuracy ?? 0) - (a[1].top1_accuracy ?? 0))
  const weakest = units[units.length - 1]
  const meaning = (
    <>
      {near.n > 0 && <>{pct(near.share_of_wrong)} of the misses have the expert's factor among the other two suggestions. </>}
      {units.length > 1 && (
        <>
          Look harder at {(UNIT_LABELS[weakest[0]] ?? weakest[0]).toLowerCase()} ({pct(weakest[1].top1_accuracy)}), where the expert
          often picks a material or a proxy product.{' '}
        </>
      )}
      {hard && hard.share_of_wrong != null && (
        <>
          {pct(hard.share_of_wrong)} of the misses are wrong for every model tested ({hard.models.length + 1}), so switching models
          helps little.
        </>
      )}
    </>
  )
  const head = { fontSize: 13, color: C.muted, margin: '0 0 8px' }
  return (
    <Section
      title={title}
      how={`The ${badcases.wrong_top1} first suggestions (of ${badcases.activities}) that differ from the expert: by the step where they went wrong, and accuracy by the kind of unit.`}
      meaning={meaning}
    >
      <div className="two-col">
        <div>
          <p style={head}>By step</p>
          <div style={{ display: 'flex', height: 22, borderRadius: 7, overflow: 'hidden', marginBottom: 8 }} aria-hidden>
            {CAUSES.filter((c) => (badcases.causes[c.key].share_of_wrong ?? 0) >= 0.05).map((c) => (
              <div
                key={c.key}
                style={{
                  width: pct(badcases.causes[c.key].share_of_wrong, 1),
                  background: c.color,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  fontSize: 11.5,
                  fontWeight: 600,
                  color: C.pine,
                }}
              >
                {pct(badcases.causes[c.key].share_of_wrong)}
              </div>
            ))}
          </div>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13.5 }}>
            <tbody>
              {CAUSES.map((c) => (
                <tr key={c.key} style={{ borderBottom: `1px solid ${C.lineSoft}` }}>
                  <td style={{ padding: '6px 0', color: c.key === 'declined' ? C.muted : C.ink }}>
                    <span style={{ display: 'inline-block', width: 10, height: 10, borderRadius: 3, background: c.color, marginRight: 8 }} />
                    {c.label}
                  </td>
                  <td style={{ textAlign: 'right', ...NUM }}>{badcases.causes[c.key].n}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div>
          <p style={head}>First suggestion right, by unit ({MIN_GROUP}+ activities)</p>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13.5 }}>
            <tbody>
              {units.map(([key, g]) => (
                <tr key={key} style={{ borderBottom: `1px solid ${C.lineSoft}` }}>
                  <td style={{ padding: '6px 0', whiteSpace: 'nowrap' }}>{UNIT_LABELS[key] ?? key}</td>
                  <td style={{ padding: '0 10px', width: '35%' }}>
                    <Bar share={g.top1_accuracy ?? 0} color={(g.top1_accuracy ?? 0) < 0.6 ? C.amber : C.leafSoft} height={8} />
                  </td>
                  <td style={{ textAlign: 'right', ...NUM }}>{pct(g.top1_accuracy)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </Section>
  )
}

// ---------- 报告草稿：数字对不对、花多少（12/21） ----------

const REPORT_SETTINGS: [keyof ReportEvaluation['settings'], string][] = [
  ['thinking_on', 'Reasoning throughout'],
  ['thinking_off', 'Fast throughout'],
  ['fast_draft', 'Fast draft, reasoning only for sections sent back'],
]

function ReportCard({ report }: { report: ReportEvaluation | null }) {
  const title = 'Report drafts: are the numbers right, and at what cost?'
  if (!report || !Object.keys(report.settings).length) {
    return (
      <Section title={title} how="Whole reports drafted on the demo study; every number checked by code against the results.">
        <NotMeasured command="uv run scripts/evaluate_report.py --publish" />
      </Section>
    )
  }
  const cur = report.current ? report.settings[report.current] : undefined
  const base = report.settings.thinking_on
  const fast = report.settings.thinking_off
  const less = (a?: number, b?: number) => (a != null && b ? Math.round((1 - a / b) * 100) : null)
  const tokens = less(cur?.tokens_median, base?.tokens_median)
  const time = less(cur?.llm_seconds_median, base?.llm_seconds_median)
  const cell = { padding: '7px 0', textAlign: 'right' as const, ...NUM }
  return (
    <Section
      title={title}
      how={`Whole report drafted ${report.runs} times per setting on the ${report.study ?? 'demo study'}; every number in the text is checked by code against the results.`}
      meaning={
        cur &&
        report.current !== 'thinking_on' &&
        tokens != null && (
          <>
            The current setting uses {tokens}% fewer tokens{time != null ? ` and ${time}% less LLM time` : ''} than reasoning throughout,
            and{' '}
            {cur.flagged === 0
              ? 'every number was found in the results'
              : `${cur.flagged} of ${cur.numbers} numbers could not be found${base ? ` (reasoning throughout: ${base.flagged} of ${base.numbers})` : ''}`}
            .
            {fast && fast.flagged > cur.flagged ? ' Drafting fast throughout is cheaper still but left numbers that could not be found.' : ''}{' '}
            Few runs per setting, so treat the size of the gaps as approximate.
          </>
        )
      }
    >
      <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
        <thead>
          <tr style={{ color: C.muted, fontSize: 13, textAlign: 'right' }}>
            <th style={{ textAlign: 'left', fontWeight: 500, paddingBottom: 6 }}>Setting</th>
            <th style={{ fontWeight: 500 }}>Numbers not found</th>
            <th style={{ fontWeight: 500 }}>Tokens per report</th>
            <th style={{ fontWeight: 500 }}>LLM time per report</th>
          </tr>
        </thead>
        <tbody>
          {REPORT_SETTINGS.filter(([key]) => report.settings[key]).map(([key, label]) => {
            const r = report.settings[key]!
            const now = key === report.current
            return (
              <tr key={key} style={{ borderTop: `1px solid ${C.lineSoft}`, fontWeight: now ? 600 : undefined }}>
                <td style={{ padding: '7px 0' }}>
                  {label}
                  {now && <span style={{ color: C.muted, fontWeight: 400 }}> · current</span>}
                </td>
                <td style={{ ...cell, color: r.flagged ? C.amber : undefined }}>
                  {r.flagged} of {r.numbers}
                </td>
                <td style={cell}>{Math.round(r.tokens_median).toLocaleString('en')}</td>
                <td style={cell}>{r.llm_seconds_median != null ? `${r.llm_seconds_median} s` : '–'}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </Section>
  )
}

// ---------- 实际用得怎样（12/23，现算） ----------
// 其他卡片是评估脚本和专家比（固定数字）；这张从这个系统的审核决定现算，随审核变化，所以标 Live、放最后。
// 做过决定的行太少时不下结论：MIN_USAGE 行以下只列数字，“What it means”说还太少。

const MIN_USAGE = 30
const MIN_GROUP_ROWS = 10 // 一档少于 10 行：不拿它和别的档比
const USAGE_OUTCOMES: [keyof Usage['outcomes'], string][] = [
  ['kept_first', 'Kept the first suggestion'],
  ['picked_other', 'Picked the 2nd or 3rd'],
  ['searched_or_entered', 'Searched or entered another'],
  ['no_suitable', 'No suitable factor'],
]
const USAGE_GROUPS: [keyof Usage['by_group'], string][] = [
  ['quick', 'Quick confirm'],
  ['compare', 'Compare the options'],
  ['careful', 'Careful review'],
]

function UsageCard({ usage: u }: { usage: Usage }) {
  const title = 'How are the suggestions used on this system?'
  const how = (
    <>
      <span style={{ color: C.leaf, fontWeight: 600 }}>● Live.</span> Counted from the review decisions saved here (
      {u.studies} {u.studies === 1 ? 'study' : 'studies'}, {u.decided_rows} decided {u.decided_rows === 1 ? 'row' : 'rows'}), not from the
      expert evaluation; it changes as researchers review.
    </>
  )
  if (u.decided_rows === 0) {
    return (
      <Section
        title={title}
        how={
          <>
            <span style={{ color: C.leaf, fontWeight: 600 }}>● Live.</span> Counted from the review decisions saved here, not from the
            expert evaluation.
          </>
        }
      >
        <p style={{ margin: 0, color: C.soft, fontSize: 14 }}>
          No factor suggestions have been reviewed yet. Accept, change or reject suggestions in Match & review and the figures appear
          here; after about {MIN_USAGE} rows across the three review groups they show whether the groups hold.
        </p>
      </Section>
    )
  }
  const share = (n: number, of: number) => (of ? n / of : null)
  const quick = u.by_group.quick
  const quickKept = share(quick.kept_first, quick.rows)
  const changed = u.decided_rows - u.outcomes.kept_first
  const outside = u.by_group.compare.rows + u.by_group.careful.rows - u.by_group.compare.kept_first - u.by_group.careful.kept_first
  // 12/23 用户：行少时要告诉用户“再审多少行、三档都要有”才能看出规律，不只说“太少”
  const thin = USAGE_GROUPS.filter(([key]) => u.by_group[key].rows < MIN_GROUP_ROWS).map(([, label]) => label)
  const meaning =
    u.decided_rows < MIN_USAGE ? (
      <>
        Only {u.decided_rows} reviewed {u.decided_rows === 1 ? 'row' : 'rows'} so far. Review at least {MIN_USAGE} (
        {MIN_USAGE - u.decided_rows} more), with rows in all three review groups, to see whether the groups hold in real use.
      </>
    ) : (
      <>
        {quickKept != null && quick.rows >= MIN_GROUP_ROWS && (
          <>Reviewers kept {pct(quickKept)} of the Quick confirm suggestions, so a glance is usually enough there. </>
        )}
        {thin.length === 0
          ? changed > 0 &&
            (outside > changed / 2
              ? 'Most changes come from the other two groups, which is where the review time goes.'
              : 'Changes are spread across the groups.')
          : `${thin.join(' and ')} ${thin.length === 1 ? 'has' : 'have'} fewer than ${MIN_GROUP_ROWS} reviewed rows, too few to compare yet.`}
      </>
    )
  const stat = { color: C.ink, fontWeight: 600, ...NUM }
  return (
    <Section title={title} how={how} meaning={meaning}>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 12, marginBottom: 18 }}>
        {USAGE_OUTCOMES.map(([key, label]) => (
          <div key={key} style={{ background: C.canvas, borderRadius: 12, padding: '10px 14px' }}>
            <div style={{ fontSize: 13, color: C.muted }}>{label}</div>
            <div style={{ fontFamily: FONT_DISPLAY, fontSize: 24, fontWeight: 600, color: C.ink, ...NUM }}>
              {pct(share(u.outcomes[key], u.decided_rows))}
            </div>
            <div style={{ fontSize: 12.5, color: C.soft, ...NUM }}>{u.outcomes[key]} rows</div>
          </div>
        ))}
      </div>
      <div style={{ fontSize: 13, color: C.muted, marginBottom: 8 }}>First suggestion kept, by review group</div>
      <div style={{ display: 'grid', gridTemplateColumns: 'max-content minmax(0, 1fr) max-content', gap: '8px 14px', alignItems: 'center', fontSize: 14 }}>
        {USAGE_GROUPS.map(([key, label]) => {
          const g = u.by_group[key]
          const s = share(g.kept_first, g.rows)
          return (
            <div key={key} style={{ display: 'contents' }} aria-label={`${label}: ${g.rows ? pct(s) : 'no rows'}`}>
              <span>
                {label}
                <span style={{ color: C.muted, fontSize: 12.5, whiteSpace: 'nowrap' }}>
                  {' '}
                  {key === 'quick' ? `≥ ${LOW_CONFIDENCE}` : key === 'compare' ? `${CHECK_CONFIDENCE}–${LOW_CONFIDENCE}` : `< ${CHECK_CONFIDENCE}`}
                </span>
              </span>
              <Bar share={s ?? 0} />
              <span style={{ color: C.soft, ...NUM }}>{g.rows ? `${pct(s)} · ${g.rows} rows` : 'no rows yet'}</span>
            </div>
          )
        })}
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px 28px', marginTop: 16, paddingTop: 12, borderTop: `1px solid ${C.lineSoft}`, fontSize: 13.5, color: C.soft }}>
        <span>
          <span style={stat}>{pct(share(u.in_batches, u.decisions))}</span> of decisions confirmed in batches
        </span>
        <span>
          {u.seconds_per_single_row != null ? (
            <>
              <span style={stat}>~{u.seconds_per_single_row} s</span> per row reviewed one by one (median of {u.timed_rows})
            </>
          ) : (
            'Time per row: not enough one-by-one decisions yet'
          )}
        </span>
        <span>
          <span style={stat}>{u.reopened}</span> {u.reopened === 1 ? 'decision' : 'decisions'} reopened
        </span>
      </div>
    </Section>
  )
}

// ---------- 会不会从纠正里学习 ----------

function LearningCard({ memory }: { memory: MemoryGeneralization | null }) {
  const title = 'Does it learn from your corrections?'
  const curve = memory?.learning_curve
  if (!curve || curve.points.length < 2) {
    return (
      <Section title={title} how="Accuracy on unseen activities as reviewed contracts add corrections.">
        <NotMeasured command="uv run scripts/evaluate_matching.py --learning-curve" />
      </Section>
    )
  }
  const pts = curve.points
  const first = pts[0]
  const second = pts[1]
  const last = pts[pts.length - 1]
  const transfer = memory?.industry_transfer
  const industries = transfer
    ? Object.entries(transfer).filter(
        (e): e is [string, IndustryTransfer] => typeof e[1] === 'object' && e[1] !== null && 'without_memory' in e[1],
      )
    : []
  const gainFirst = (second.top1 ?? 0) - (first.top1 ?? 0)
  const gainAll = (last.top1 ?? 0) - (first.top1 ?? 0)
  const meaning = (
    <>
      {gainAll > 0 && gainFirst >= gainAll / 2 ? (
        <>Most of the gain comes after the first reviewed contract. </>
      ) : gainAll > 0 ? (
        <>Accuracy keeps rising as more contracts are reviewed. </>
      ) : (
        <>Corrections have not raised accuracy on unseen activities yet. </>
      )}
      {industries.length > 0 && (
        <>Corrections help mainly within the same industry, so the first contracts of a new industry need the closest review.</>
      )}
    </>
  )
  return (
    <Section
      title={title}
      how={`Accuracy on ${curve.test_activities} unseen activities as reviewed contracts add corrections.`}
      meaning={meaning}
    >
      <LearningChart points={pts} contracts={curve.contracts} />
      {industries.length > 0 && (
        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13, marginTop: 10 }}>
          <thead>
            <tr style={{ color: C.muted, fontSize: 12, textAlign: 'left' }}>
              <th style={{ fontWeight: 500, padding: '0 0 4px' }}>Corrections only from other industries</th>
              <th style={{ fontWeight: 500, textAlign: 'right' }}>Before</th>
              <th style={{ fontWeight: 500, textAlign: 'right' }}>After</th>
            </tr>
          </thead>
          <tbody>
            {industries.map(([key, r]) => (
              <tr key={key} style={{ borderTop: `1px solid ${C.lineSoft}` }}>
                <td style={{ padding: '5px 0' }}>{INDUSTRY_LABELS[key] ?? key}</td>
                <td style={{ textAlign: 'right', ...NUM }}>{fmtRate(r.without_memory.top1)}</td>
                <td style={{ textAlign: 'right', ...NUM }}>{fmtRate(r.memory_from_other_industries.top1)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Section>
  )
}

// 记忆评估存的是百分数（63.4），其他文件是比例（0.634）
const fmtRate = (v: number | null) => (v == null ? '–' : `${Math.round(v)}%`)

function LearningChart({ points, contracts }: { points: { contracts_reviewed: number; top1: number | null; top3: number | null }[]; contracts: number }) {
  const W = 310
  const H = 150
  const left = 34
  const right = 8
  const base = 118
  const topY = 8
  const values = points.flatMap((p) => [p.top1, p.top3]).filter((v): v is number => v != null)
  const lo = Math.max(0, Math.floor((Math.min(...values) - 5) / 10) * 10)
  const hi = Math.min(100, Math.ceil((Math.max(...values) + 5) / 10) * 10)
  const x = (c: number) => left + (c / Math.max(contracts, 1)) * (W - left - right)
  const y = (v: number) => base - ((v - lo) / (hi - lo)) * (base - topY)
  const line = (key: 'top1' | 'top3') =>
    points
      .filter((p) => p[key] != null)
      .map((p) => `${x(p.contracts_reviewed).toFixed(1)},${y(p[key] as number).toFixed(1)}`)
      .join(' ')
  const first = points[0]
  const last = points[points.length - 1]
  return (
    <figure style={{ margin: 0 }}>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" style={{ maxWidth: 420, display: 'block' }} role="img" aria-label="Top-1 and Top-3 as more contracts are reviewed">
        {[lo, (lo + hi) / 2, hi].map((v) => (
          <g key={v}>
            <line x1={left} x2={W - right} y1={y(v)} y2={y(v)} stroke={v === lo ? C.line : C.lineSoft} />
            <text x={left - 5} y={y(v) + 4} textAnchor="end" fontSize={10.5} fill={C.muted}>
              {v}%
            </text>
          </g>
        ))}
        <polyline points={line('top3')} fill="none" stroke={C.leafPale} strokeWidth={2} />
        <polyline points={line('top1')} fill="none" stroke={SHADES[0]} strokeWidth={2} />
        {points.map((p) =>
          p.top1 == null ? null : (
            <circle key={p.contracts_reviewed} cx={x(p.contracts_reviewed)} cy={y(p.top1)} r={3} fill={SHADES[0]}>
              <title>{`${p.contracts_reviewed} contracts reviewed: Top-1 ${fmtRate(p.top1)}, Top-3 ${fmtRate(p.top3)}`}</title>
            </circle>
          ),
        )}
        {[0, ...points.map((p) => p.contracts_reviewed).filter((c) => c >= contracts / 4)].map((c) => (
          <text key={c} x={x(c)} y={base + 14} textAnchor="middle" fontSize={10.5} fill={C.soft}>
            {c}
          </text>
        ))}
        <text x={(left + W) / 2} y={H - 2} textAnchor="middle" fontSize={10.5} fill={C.muted}>
          contracts reviewed
        </text>
      </svg>
      <Legend
        items={[
          [SHADES[0], `Top-1 ${fmtRate(first.top1)} → ${fmtRate(last.top1)}`],
          [C.leafPale, `Top-3 ${fmtRate(first.top3)} → ${fmtRate(last.top3)}`],
        ]}
      />
    </figure>
  )
}
