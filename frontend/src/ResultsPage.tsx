import { useEffect, useMemo, useState } from 'react'
import { Alert, Button, Segmented, Select, Spin, Table, Tooltip, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import {
  ApiError,
  getResults,
  getUncertainty,
  type Datapoint,
  type MissingReason,
  type ResultFlow,
  type Results,
  type Uncertainty,
} from './api'
import { formatNumber, formatRange, impactScale, LONG_NAMES, MISSING_TEXT, perUnit, shareText, SHORT_NAMES } from './format'
import ExportButtons from './ExportButtons'
import Icon from './Icon'
import ReportDrawer from './ReportDrawer'
import InterpretationPanel, { type FixStep, type View } from './InterpretationPanel'
import type { Go } from './pages'
import ReliabilityPanel from './ReliabilityPanel'
import ScenariosPanel from './ScenariosPanel'
import { C, FONT_DISPLAY, NUM } from './theme'
import { ArrowLink, Bar, CalmNote, Card, Mono, NoStudy, PageHeader } from './ui'

// ④ 结果页（M4 #11 + M6 #19 + S5；10/23 照“舒适版”效果图）：
// 上面一张卡片四格——选影响指标 / 每功能单位的总量 / 覆盖率 / 还没算进去的条数；
// 下面 Analysis 卡片三个标签（11/3 用户要求合并，按“回答哪个问题”分）：
// - Breakdown：排放主要来自哪里？（热点 阶段 × 类别 + 最大贡献，原 Hotspots / Contributors）
// - Reliability：这个数有多可信？（不确定性 FR-34 + 数据质量 S1 + 换因子 S5，一张表，见 ReliabilityPanel）
// - Scenarios：改哪里最有用？（12/25 减排情景，见 ScenariosPanel）
// - Raw data：按 阶段 → 过程 → flow 分组的清单；“Not counted” = 原 Completeness（没算进去的 flow 和原因）
// 每功能单位的总量下面写 95% 范围（不确定性分析）。
// 算不出的 flow 不当 0：显示原因，并在覆盖率里说明有几条没算进去。kg 太大时整页改用 t。

type Tab = 'breakdown' | 'reliability' | 'scenarios' | 'raw'
type RawView = 'all' | 'missing'

// 表格的一行：阶段、过程或 flow（阶段和过程用 children 展开成树）
interface Row {
  key: string
  level: 'stage' | 'process' | 'flow'
  name: string
  value: number | null // 每功能单位
  flow?: ResultFlow
  children?: Row[]
}

function missingSummary(missing: Partial<Record<MissingReason, number>>) {
  return Object.entries(missing)
    .map(([reason, n]) => `${n} ${MISSING_TEXT[reason as MissingReason]}`)
    .join(', ')
}

interface Props {
  datapoint: Datapoint | null
  onOpenFlow?: (activityId: number, step: FixStep) => void // 完整性列表里点一条 flow：跳到能处理它的页面
  go?: Go
}

// 上面那张卡片的一格
// 顶部四格：宽时一行四格；卡片窄（< 860 px，如 1024 宽的窗口）时变成两行两格，数字和单位不再被挤成一列（10/28 修）
const SUMMARY_CSS = `
.rs-wrap { container-type: inline-size; }
/* 10/30：第二格多分一点宽度，大数字随卡片宽度在 30–40 px 之间缩放，单位始终和数字同一行（原来窄窗口时单位掉到下一行） */
/* 12/21 用户：更美观 → 指标那格窄一点，后三格的大数字同一字体同一大小、单位同一种浅色，第二行（范围 / 进度条 / 链接）对齐在同一高度 */
.rs-grid { display: grid; grid-template-columns: minmax(200px, 0.8fr) minmax(0, 1.4fr) minmax(0, 1fr) minmax(0, 1fr); align-items: stretch; }
.rs-unit { color: ${C.muted}; font-size: 14.5px; white-space: nowrap; }
.rs-sub { margin-top: 10px; min-height: 22px; display: flex; align-items: center; gap: 6px; }
.rs-big { font-size: clamp(30px, 3.2cqi, 40px); }
.rs-cell { padding: 20px 26px; min-width: 0; border-right: 1px solid ${C.lineSoft}; }
.rs-cell:last-child { border-right: 0; }
@container (max-width: 860px) {
  .rs-grid { grid-template-columns: 1fr 1fr; }
  .rs-cell:nth-child(2n) { border-right: 0; }
  .rs-cell:nth-child(-n + 2) { border-bottom: 1px solid ${C.lineSoft}; }
}
`

function Cell({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="rs-cell">
      <div style={{ fontSize: 13, fontWeight: 600, color: C.soft, marginBottom: 6 }}>{label}</div>
      {children}
    </div>
  )
}

const DISMISS_KEY = 'cradle.dismissed-notes'

export default function ResultsPage({ datapoint, onOpenFlow, go }: Props) {
  const [results, setResults] = useState<Results | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reportOpen, setReportOpen] = useState(false) // 12/21 报告草稿（11 的 ⑤）：右侧抽屉
  const [code, setCode] = useState<string | null>(null)
  const [tab, setTab] = useState<Tab>('breakdown')
  const [rawView, setRawView] = useState<RawView>('all')
  const [uncertainty, setUncertainty] = useState<Uncertainty | null>(null)
  const [uncertaintyError, setUncertaintyError] = useState<string | null>(null)
  const [version, setVersion] = useState(0) // 改了 DQR 分 → 重新算范围
  // 12/15 关掉的提示：按研究记在浏览器里（看过、确认过的不再显示）；浏览器不让存时只在这次有效
  const [dismissedAll, setDismissedAll] = useState<Record<string, string[]>>(() => {
    try {
      return JSON.parse(localStorage.getItem(DISMISS_KEY) ?? '{}') as Record<string, string[]>
    } catch {
      return {}
    }
  })
  const dismissed = dismissedAll[String(datapoint?.id)] ?? []
  function dismiss(w: string) {
    const next = { ...dismissedAll, [String(datapoint?.id)]: [...dismissed, w] }
    setDismissedAll(next)
    try {
      localStorage.setItem(DISMISS_KEY, JSON.stringify(next))
    } catch {
      // 存不了就算了：这次已经关掉
    }
  }
  // 12/15 分摊的阶段（份额 < 1）：结果里只算一部分
  const allocated = useMemo(() => {
    const out = new Map<string, number>()
    for (const st of results?.stages ?? [])
      for (const p of st.processes)
        for (const f of p.flows) if (f.allocation_share != null && f.allocation_share < 1) out.set(st.name, f.allocation_share)
    return [...out.entries()]
  }, [results])

  useEffect(() => {
    if (!datapoint) return
    getResults(datapoint.id)
      .then((r) => {
        setResults(r)
        setCode(r.categories[0]?.code ?? null)
      })
      .catch((e: unknown) => setError(e instanceof ApiError ? e.message : 'Could not load results.'))
  }, [datapoint])

  const category = results?.categories.find((c) => c.code === code) ?? null
  const counted = (category?.coverage.with_value ?? 0) > 0

  // 不确定性（FR-34）：顶部卡片的 95% 范围和 Reliability 标签共用一次计算
  useEffect(() => {
    if (!results || !code || !counted) return
    let active = true
    getUncertainty(results.datapoint_id, code)
      .then((u) => {
        if (!active) return
        setUncertainty(u)
        setUncertaintyError(null)
      })
      .catch((e: unknown) => active && setUncertaintyError(e instanceof ApiError ? e.message : 'Could not work out the range.'))
    return () => {
      active = false
    }
  }, [results, code, counted, version])
  const range = uncertainty && uncertainty.category === code ? uncertainty : null

  const rows = useMemo<Row[]>(() => {
    if (!results || !code) return []
    const flowRows = (flows: ResultFlow[]): Row[] =>
      flows.map((f) => ({ key: `f${f.activity_id}`, level: 'flow', name: f.name, value: f.impacts[code], flow: f }))
    return results.stages.map((s) => ({
      key: `s${s.id ?? 'none'}`,
      level: 'stage',
      name: s.name,
      value: s.totals[code],
      // 阶段里只有一个过程、而且和阶段同名（专家 Matrix 常见）：不再重复一层，flow 直接挂在阶段下（10/28 修）
      children:
        s.processes.length === 1 && s.processes[0].name === s.name
          ? flowRows(s.processes[0].flows)
          : s.processes.map((p) => ({
        key: `s${s.id ?? 'none'}-p${p.id ?? 'none'}`,
        level: 'process',
        name: p.name,
        value: p.totals[code],
        children: flowRows(p.flows),
      })),
    }))
  }, [results, code])

  const header = (actions?: React.ReactNode) => (
    <PageHeader title="Results" subtitle="Impact per functional unit and where it comes from." actions={actions} />
  )
  if (!datapoint) {
    return (
      <>
        {header()}
        <NoStudy />
      </>
    )
  }
  if (error)
    return (
      <>
        {header()}
        <Alert type="info" title={error} showIcon />
      </>
    )
  if (!results || !category) return <Spin style={{ display: 'block', marginTop: 48 }} />

  const scale = impactScale(category.unit, category.per_fu)
  const k = scale.factor
  const total = category.per_fu
  const share = (v: number | null) =>
    v === null || total === 0 ? '' : `${Math.round((v / total) * 1000) / 10}%`
  const fu = perUnit(results.functional_unit)
  const { coverage } = category
  const notCounted = coverage.flows - coverage.with_value
  const shortName = SHORT_NAMES[category.code] ?? category.name

  const columns: TableColumnsType<Row> = [
    {
      title: 'Stage / process / flow',
      dataIndex: 'name',
      width: 320,
      // 名字放在 inline-block 里：长名字折行时和第一行对齐，不会折回到最左边
      render: (name: string, r) => (
        <span style={{ display: 'inline-block', verticalAlign: 'top', width: 'calc(100% - 64px)' }}>
          {r.level === 'flow' ? (
            // flow 名最多两行，再长显示省略号，悬停看全名
            <Typography.Paragraph ellipsis={{ rows: 2, tooltip: name }} style={{ margin: 0 }}>
              {name}
            </Typography.Paragraph>
          ) : (
            <Typography.Text strong={r.level === 'stage'}>{name}</Typography.Text>
          )}
        </span>
      ),
    },
    {
      title: 'Quantity',
      width: 180,
      render: (_, r) => {
        const f = r.flow
        if (!f || f.quantity === null) return null
        return <Mono style={{ whiteSpace: 'nowrap' }}>{`${formatNumber(f.quantity)} ${f.unit ?? ''}`}</Mono>
      },
    },
    {
      title: 'Factor',
      render: (_, r) => {
        const f = r.flow
        if (!f?.factor) return null
        const converted =
          f.conversion_factor !== null && f.conversion_factor !== 1 && f.converted_quantity !== null
            ? ` · ${formatNumber(f.converted_quantity)} ${f.factor.unit} after conversion`
            : ''
        return (
          <div>
            <Typography.Text ellipsis={{ tooltip: f.factor.name }}>{f.factor.name}</Typography.Text>
            <div style={{ color: C.muted, fontSize: 12.5 }}>
              per {f.factor.unit} · {f.factor.source}
              {converted}
            </div>
          </div>
        )
      },
    },
    {
      title: `${scale.unit} / FU`,
      align: 'right',
      width: 150,
      render: (_, r) => {
        if (r.value !== null) {
          return <Mono style={{ fontWeight: r.level !== 'flow' ? 600 : 400 }}>{formatNumber(r.value * k)}</Mono>
        }
        const reason = r.flow?.missing[category.code]
        // 一行短字 “Not counted”，原因放到悬停提示里（10/28 修：以前每行折成两行琥珀字）
        return reason ? (
          <Tooltip title={`Not counted: ${MISSING_TEXT[reason]}`}>
            <span style={{ color: C.amber, fontSize: 12.5, whiteSpace: 'nowrap' }}>Not counted</span>
          </Tooltip>
        ) : (
          <span style={{ color: C.faint }}>—</span>
        )
      },
    },
    { title: 'Share', align: 'right', width: 80, render: (_, r) => <Mono muted>{share(r.value)}</Mono> },
  ]

  const panel = (view: View) => (
    <InterpretationPanel
      datapointId={results.datapoint_id}
      category={category.code}
      shortName={shortName}
      onOpenFlow={onOpenFlow}
      show={view}
      scale={scale}
    />
  )

  return (
    <div>
      {header(
        // 12/21 用户：报告不单独开页面 → Export 旁边一个按钮，打开右侧抽屉
        <span style={{ display: 'flex', gap: 10 }}>
          <Button onClick={() => setReportOpen(true)} icon={<Icon name="book" size={16} />}>
            Draft report
          </Button>
          <ExportButtons datapointId={results.datapoint_id} />
        </span>,
      )}
      <ReportDrawer datapointId={results.datapoint_id} open={reportOpen} onClose={() => setReportOpen(false)} />

      {/* 四格：指标 / 每功能单位 / 覆盖率 / 还没算进去的 */}
      <Card padding={0} style={{ marginBottom: 18 }}>
        <style>{SUMMARY_CSS}</style>
        <div className="rs-wrap">
        <div className="rs-grid">
          <Cell label="Impact category">
            <Select
              aria-label="Impact category"
              value={category.code}
              onChange={(v) => setCode(String(v))}
              style={{ width: '100%' }}
              // 框里只显示短名字（GWP100），下拉列表里仍是完整的 “GWP100 · climate change”（10/30：第一格变窄后不再被截断）
              labelRender={({ value }) => SHORT_NAMES[String(value)] ?? String(value)}
              // 下拉列表按内容宽度展开，完整名字（GWP100 · climate change）不被截断
              popupMatchSelectWidth={false}
              options={results.categories.map((c) => ({
                value: c.code,
                label: `${SHORT_NAMES[c.code] ?? c.name}${LONG_NAMES[c.code] ? ` · ${LONG_NAMES[c.code]}` : ''}`,
                title: `${c.method} — ${c.name} (${c.unit})`,
              }))}
            />
          </Cell>
          <Cell label="Per functional unit">
            <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, whiteSpace: 'nowrap' }}>
              <span
                data-testid="total-per-fu"
                className="rs-big"
                style={{ fontFamily: FONT_DISPLAY, fontWeight: 600, letterSpacing: -0.6, lineHeight: 1.1, color: C.ink, ...NUM }}
              >
                {/* 一条都没算进去时不显示 0（不是“排放为 0”，而是还没有结果） */}
                {coverage.with_value === 0 ? '—' : formatNumber(category.per_fu * k)}
              </span>
              <span
                title={coverage.with_value === 0 ? undefined : `${scale.unit} / ${fu}`}
                className="rs-unit"
                style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis' }}
              >{/* 连字符换成不断行的连字符：man-day、CO2-eq 不会拆到两行 */}
                {coverage.with_value === 0 ? 'No flows counted yet' : `${scale.unit} / ${fu}`.replace(/-/g, '\u2011')}</span>
            </div>
            {coverage.with_value > 0 && range && (
              <Tooltip title="95% of 10,000 simulated runs fall in this range, given the data quality of each flow. See Reliability.">
                <div className="rs-sub" style={{ color: C.soft, fontSize: 13.5, whiteSpace: 'nowrap' }}>
                  95% range{' '}
                  <span data-testid="total-range" style={{ color: C.ink, fontWeight: 500, ...NUM }}>
                    {formatRange(range.low * k, range.high * k)}
                  </span>
                </div>
              </Tooltip>
            )}
          </Cell>
          <Cell label="Coverage">
            <div style={{ display: 'flex', alignItems: 'baseline', gap: 6 }}>
              <span className="rs-big" style={{ fontFamily: FONT_DISPLAY, fontWeight: 600, letterSpacing: -0.6, lineHeight: 1.1, color: C.ink, ...NUM }}>
                {coverage.with_value}
              </span>
              <span className="rs-unit">of {coverage.flows} flows</span>
            </div>
            <div className="rs-sub">
              <div style={{ flex: 1 }}>
                <Bar share={coverage.share} height={6} color={C.leaf} />
              </div>
            </div>
          </Cell>
          <Cell label="Not counted yet">
            {notCounted > 0 ? (
              <>
                <Tooltip title={missingSummary(coverage.missing)}>
                  <div style={{ display: 'flex', alignItems: 'baseline', gap: 6 }}>
                    <span className="rs-big" style={{ fontFamily: FONT_DISPLAY, fontWeight: 600, letterSpacing: -0.6, lineHeight: 1.1, color: C.ink, ...NUM }}>
                      {notCounted}
                    </span>
                    <span className="rs-unit">flows</span>
                  </div>
                </Tooltip>
                <div className="rs-sub">
                  {/* 12/21 用户：原来的 “Resolve in Match & review” 折成两行 → 短说法，一行 */}
                  <ArrowLink onClick={() => (go ? go('review') : (setTab('raw'), setRawView('missing')))}>Review them</ArrowLink>
                </div>
              </>
            ) : (
              <div className="rs-sub" style={{ color: C.leaf, fontWeight: 500 }}>Every flow is counted</div>
            )}
          </Cell>
        </div>
        </div>
      </Card>

      {/* 12/15：提示可以关掉（按研究记在浏览器里）；分摊的阶段写明只算多少 */}
      {results.warnings
        .filter((w) => !dismissed.includes(w))
        .map((w) => (
          <CalmNote key={w} style={{ marginBottom: 14 }} onClose={() => dismiss(w)}>
            {w}
          </CalmNote>
        ))}
      {allocated.length > 0 && (
        <Typography.Paragraph type="secondary" style={{ fontSize: 13, margin: '0 0 14px' }}>
          {allocated.map(([stage, share]) => `${stage} is counted at ${shareText(share, 1)}`).join('; ')} (allocation
          set in Goal &amp; Scope). The inventory and the process map show the full amounts from the file.
        </Typography.Paragraph>
      )}

      <Card
        title="Analysis"
        extra={
          <Segmented<Tab>
            value={tab}
            onChange={setTab}
            // 11/3：三个按钮一样宽（block = 平分整个宽度），观感更整齐；窄窗口时不超出卡片
            block
            style={{ width: 432, maxWidth: '100%' }}
            options={[
              { value: 'breakdown', label: 'Breakdown' },
              { value: 'reliability', label: 'Reliability' },
              // 12/25 减排情景（11 的 ⑦）
              { value: 'scenarios', label: 'Scenarios' },
              // 11/3：三个标签一样短；没算进去的条数在顶部 “Not counted yet” 和 Raw data 里的筛选上
              { value: 'raw', label: 'Raw data' },
            ]}
          />
        }
        padding="18px 24px 24px"
      >
        {tab === 'breakdown' && panel('breakdown')}
        {tab === 'reliability' && (
          <ReliabilityPanel
            datapointId={results.datapoint_id}
            category={category.code}
            shortName={shortName}
            scale={scale}
            uncertainty={range}
            uncertaintyError={uncertaintyError}
            onSaved={() => setVersion((v) => v + 1)}
          />
        )}
        {tab === 'scenarios' && (
          <ScenariosPanel
            datapointId={results.datapoint_id}
            category={category.code}
            shortName={shortName}
            scale={scale}
            flows={results.stages.flatMap((st) => st.processes.flatMap((p) => p.flows))}
          />
        )}
        {tab === 'raw' && notCounted > 0 && (
          <Segmented<RawView>
            size="small"
            value={rawView}
            onChange={setRawView}
            style={{ marginBottom: 14 }}
            options={[
              { value: 'all', label: `All ${coverage.flows} flows` },
              { value: 'missing', label: `Not counted ${notCounted}` },
            ]}
          />
        )}
        {tab === 'raw' && rawView === 'missing' && notCounted > 0 && panel('completeness')}
        {tab === 'raw' && (rawView === 'all' || notCounted === 0) && (
          <Table<Row>
            size="small"
            rowKey="key"
            columns={columns}
            dataSource={rows}
            pagination={false}
            // 固定列宽：窗口变窄时不再把第一列挤成一个字一行（10/30 修），放不下就左右滚动
            tableLayout="fixed"
            scroll={{ x: 990 }}
            // 默认全部展开（阶段和过程）；研究员可以收起不看的
            expandable={{
              defaultExpandedRowKeys: rows.flatMap((r) => [r.key, ...(r.children ?? []).map((c) => c.key)]),
            }}
          />
        )}
      </Card>
    </div>
  )
}
