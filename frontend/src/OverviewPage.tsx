import { useEffect, useState } from 'react'
import { Button } from 'antd'
import {
  getGoalScope,
  getInterpretation,
  listMappings,
  type DashboardRow,
  type Datapoint,
  type GoalScope,
  type Interpretation,
  type Mapping,
} from './api'
import ExportButtons from './ExportButtons'
import { formatImpact, impactScale, isRoutine, perUnit, SHORT_NAMES } from './format'
import Icon, { type IconName } from './Icon'
import type { Go, Page } from './pages'
import RecentActivity from './RecentActivity'
import Status, { type Tone } from './Status'
import { C, FONT_DISPLAY } from './theme'
import { Amp, ArrowLink, Bar, Card, IconBox, Mono, PageHeader } from './ui'

// 研究总览（10/23 新增，照“舒适版”效果图）：打开一个研究先看到——
// 下一步该做什么（一张提示卡 + 直达按钮）、四步各自的状态、影响主要来自哪里、最近操作。
// 数字都来自已有接口（dashboard / goal-scope / mappings / interpretation），和各页一致。

interface Props {
  datapoint: Datapoint
  row: DashboardRow | undefined
  refreshKey: number
  go: Go
  onViewActivity: () => void
}

// “下一步”提示卡的内容：按后端给的 next_step
function nextCard(row: DashboardRow, routine: number): { icon: IconName; title: string; text: string; page: Page; button: string } {
  const unmatched = row.activities - row.matched
  switch (row.next_step) {
    case 'goal_scope':
      return {
        icon: 'target',
        // 12/21：先导入、后检查 → 这时文件已经填好了阶段（和功能单位的换算），研究员核对并补上其余的
        title: 'Check the goal and scope',
        text: 'The stages came from the imported file. Check the functional unit and its reference amount, and choose the impact categories.',
        page: 'goal',
        button: 'Open Goal & Scope',
      }
    case 'upload':
      return {
        icon: 'upload',
        title: 'Import the activity data',
        // 12/21 用户：导入是一开始就做的事 → 新研究先导入；Matrix 会把阶段、换算、分摊填进 Goal & Scope
        text: row.goal_scope_complete
          ? 'Add a Matrix or an activity file; the agent then classifies it and suggests emission factors.'
          : 'Start here: add a Matrix or an activity file. Its stages fill in Goal & Scope, which you check next.',
        page: 'inventory',
        button: 'Open Inventory',
      }
    case 'match':
      return {
        icon: 'sparkle',
        title: 'Match emission factors',
        text: `${unmatched} ${unmatched === 1 ? 'activity has' : 'activities have'} no suggested factor yet. Run the matching on the Match & review page.`,
        page: 'review',
        button: 'Open Match & review',
      }
    case 'review':
      return {
        icon: 'review',
        title: 'Continue with Match & review',
        text:
          `${row.to_review} suggested ${row.to_review === 1 ? 'factor is' : 'factors are'} waiting.` +
          (routine > 0
            ? ` ${routine} of them ${routine === 1 ? 'has' : 'have'} high confidence and can be accepted together.`
            : ' Check each one and accept, change or mark it.'),
        page: 'review',
        button: 'Open Match & review',
      }
    default:
      return {
        icon: 'results',
        title: 'The results are ready',
        text: 'Every factor is reviewed. See where the impact comes from and export the dataset.',
        page: 'results',
        button: 'Open Results',
      }
  }
}

function StepCard({
  icon,
  title,
  tone,
  status,
  value,
  text,
  progress,
  link,
  onOpen,
}: {
  icon: IconName
  title: string
  tone: Tone
  status: string
  value: string
  text: string
  progress?: number
  link: string
  onOpen: () => void
}) {
  return (
    <Card padding="20px 22px" style={{ display: 'flex', flexDirection: 'column' }} ariaLabel={title}>
      <div style={{ display: 'flex', flexDirection: 'column', minHeight: 130, height: '100%' }}>
        {/* 10/30：标题不折行（侧栏加宽后 1280 宽时 "Goal & Scope" 会被拆成两行） */}
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
          <span style={{ display: 'flex', alignItems: 'center', gap: 8, color: C.soft, fontWeight: 600, fontSize: 14, whiteSpace: 'nowrap' }}>
            <span style={{ color: C.muted, display: 'flex' }}>
              <Icon name={icon} size={18} />
            </span>
            {title}
          </span>
          <Status tone={tone}>{status}</Status>
        </div>
        <div
          title={value} // 太长被截断时（如功能单位）悬停看全文
          style={{
            fontFamily: FONT_DISPLAY,
            fontSize: 30,
            fontWeight: 600,
            letterSpacing: -0.5,
            marginTop: 14,
            whiteSpace: 'nowrap',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
          }}
        >
          {value}
        </div>
        <div style={{ color: C.muted, fontSize: 13.5 }}>{text}</div>
        {/* 12/21 用户：只有 Match & review 有进度条，它的链接比别的卡片低一截 → 每张卡都留出进度条的位置 */}
        <div style={{ marginTop: 10, height: 6 }}>{progress !== undefined && <Bar share={progress} height={6} />}</div>
        <div style={{ marginTop: 'auto', paddingTop: 14 }}>
          <ArrowLink onClick={onOpen}>{link}</ArrowLink>
        </div>
      </div>
    </Card>
  )
}

export default function OverviewPage({ datapoint, row, refreshKey, go, onViewActivity }: Props) {
  const [gs, setGs] = useState<GoalScope | null>(null)
  const [mappings, setMappings] = useState<Mapping[]>([])
  const [interp, setInterp] = useState<Interpretation | null>(null)
  const headCode = row?.headline && row.headline.counted > 0 ? row.headline.code : null

  useEffect(() => {
    let active = true
    getGoalScope(datapoint.id)
      .then((g) => active && setGs(g))
      .catch(() => {})
    listMappings(datapoint.id)
      .then((m) => active && setMappings(m))
      .catch(() => {})
    return () => {
      active = false
    }
  }, [datapoint.id, refreshKey])

  useEffect(() => {
    if (!headCode) return
    let active = true
    getInterpretation(datapoint.id, headCode)
      .then((d) => active && setInterp(d))
      .catch(() => {})
    return () => {
      active = false
    }
  }, [datapoint.id, headCode, refreshKey])

  const routine = mappings.filter(isRoutine).length
  const subtitle = [row?.project_name, gs?.goal || (gs?.functional_unit ? `per ${gs.functional_unit}` : null)]
    .filter(Boolean)
    .join(' · ')

  if (!row) {
    return <PageHeader title={datapoint.name} subtitle={subtitle} />
  }

  const next = nextCard(row, routine)
  const h = row.headline
  const counted = h ? h.counted : 0
  const scale = h ? impactScale(h.unit, h.per_fu) : { factor: 1, unit: '' }
  const fuText = perUnit(row.functional_unit)
  const stageCount = gs?.stages.length ?? 0
  const catCount = gs?.impact_categories.length ?? 0
  const notMatched = row.activities - row.matched
  const unclassified = row.activities - (row.classified ?? row.activities)

  const contributors = interp && interp.category === headCode ? interp.top_contributors.slice(0, 4) : []
  const contribScale = interp ? impactScale(interp.unit, interp.total) : scale

  return (
    <>
      <PageHeader title={datapoint.name} subtitle={subtitle} actions={<ExportButtons datapointId={datapoint.id} />} />

      {/* 下一步该做什么 */}
      <Card padding="22px 26px" style={{ marginBottom: 18 }} ariaLabel="Next step">
        <div style={{ display: 'flex', alignItems: 'center', gap: 20 }}>
          <IconBox name={next.icon} size={48} />
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ fontFamily: FONT_DISPLAY, fontSize: 20, fontWeight: 600 }}><Amp>{next.title}</Amp></div>
            <div style={{ color: C.soft, marginTop: 3 }}>{next.text}</div>
          </div>
          <Button type="primary" onClick={() => go(next.page)} icon={<Icon name="arrow" size={17} />} iconPlacement="end">
            {next.button}
          </Button>
        </div>
      </Card>

      {/* 四步各自的状态 */}
      <div className="cradle-grid-4" style={{ display: 'grid', gap: 18, marginBottom: 18 }}>
        <StepCard
          icon="target"
          title="Goal & Scope"
          tone={row.goal_scope_complete ? 'done' : 'attention'}
          status={row.goal_scope_complete ? 'Done' : 'Not set'}
          // 10/30：大字写 “4 stages”（只写数字看不懂）；功能单位在页面标题下面已经写了，不再重复、也不会被截断
          value={row.goal_scope_complete ? `${stageCount} ${stageCount === 1 ? 'stage' : 'stages'}` : '—'}
          text={`${catCount} impact ${catCount === 1 ? 'category' : 'categories'}`}
          link="Edit"
          onOpen={() => go('goal')}
        />
        <StepCard
          icon="inventory"
          title="Inventory"
          // 12/16 修：Inventory 这一步做完 = 全部分好类（匹配已挪到 Match & review）
          tone={row.activities === 0 ? 'idle' : unclassified === 0 ? 'done' : 'attention'}
          status={row.activities === 0 ? 'Not started' : unclassified === 0 ? 'Done' : 'In progress'}
          value={String(row.activities)}
          text={
            row.activities === 0
              ? 'no activities yet'
              : `activities from ${row.files} ${row.files === 1 ? 'file' : 'files'}` + (unclassified ? ` · ${unclassified} not classified` : '')
          }
          link={row.activities === 0 ? 'Import data' : 'Open inventory'}
          onOpen={() => go('inventory')}
        />
        <StepCard
          icon="review"
          title="Match & review"
          tone={row.matched === 0 ? 'idle' : row.to_review === 0 ? 'done' : 'attention'}
          status={row.matched === 0 ? 'Not started' : row.to_review === 0 ? 'Done' : 'In progress'}
          value={`${row.reviewed} / ${row.activities}`}
          text={`factors reviewed` + (row.to_review ? ` · ${row.to_review} waiting` : '') + (notMatched ? ` · ${notMatched} not matched` : '')}
          progress={row.activities ? row.reviewed / row.activities : 0}
          link={row.to_review ? 'Continue reviewing' : 'Open review'}
          onOpen={() => go('review')}
        />
        <StepCard
          icon="results"
          title="Results"
          tone={!h || counted === 0 ? 'idle' : counted === h.flows ? 'done' : 'idle'}
          status={!h || counted === 0 ? 'Not yet' : counted === h.flows ? 'Complete' : 'Partial'}
          value={h && counted > 0 ? `${formatImpact(h.per_fu * scale.factor)} ${scale.unit.split(' ')[0]}` : '—'}
          text={
            h && counted > 0
              ? `${scale.unit.split(' ').slice(1).join(' ')} per ${fuText}${counted < h.flows ? ' (partial)' : ''}`
              : 'appear once factors are accepted'
          }
          link="See results"
          onOpen={() => go('results')}
        />
      </div>

      <div className="cradle-grid-2" style={{ display: 'grid', gap: 18 }}>
        <Card
          title="Where the impact comes from"
          extra={
            h ? (
              <span style={{ color: C.muted, fontSize: 13 }}>
                {SHORT_NAMES[h.code] ?? h.name} · {contribScale.unit} per {fuText}
              </span>
            ) : undefined
          }
        >
          {contributors.length === 0 ? (
            <p style={{ color: C.muted, margin: '6px 0 0' }}>
              Nothing counted yet. The largest sources appear here once factors are accepted.
            </p>
          ) : (
            <div role="list" aria-label="Largest sources">
              {contributors.map((c, i) => (
                <div
                  role="listitem"
                  key={c.activity_id}
                  style={{
                    display: 'grid',
                    gridTemplateColumns: 'minmax(0, 1.3fr) minmax(80px, 1fr) 60px 56px', // 12/21 用户：名字有空间却被截断 → 名字列分得多一些
                    gap: 14,
                    alignItems: 'center',
                    padding: '9px 0',
                  }}
                >
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={c.name}>
                    {c.name}
                  </span>
                  <Bar share={c.share} color={i === 0 ? C.leafSoft : C.leafPale} />
                  <Mono style={{ textAlign: 'right' }}>{formatImpact(c.value * contribScale.factor)}</Mono>
                  <Mono muted style={{ textAlign: 'right' }}>
                    {`${Math.round(c.share * 1000) / 10}%`}
                  </Mono>
                </div>
              ))}
            </div>
          )}
        </Card>
        <Card
          title="Recent activity"
          extra={
            <Button type="link" style={{ padding: 0, fontWeight: 500 }} onClick={onViewActivity}>
              View all
            </Button>
          }
          padding="8px 24px 14px"
        >
          <RecentActivity datapointId={datapoint.id} refreshKey={refreshKey} limit={3} />
        </Card>
      </div>
    </>
  )
}
