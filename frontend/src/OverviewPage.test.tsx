import { fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import FactorsPage from './FactorsPage'
import OverviewPage from './OverviewPage'
import RecentActivity from './RecentActivity'
import type { DashboardRow, Mapping } from './api'
import { fakeBackend } from './testUtils'

const DP = { id: 3, project_id: 1, name: 'Contract A', goal_scope_complete: true }

const ROW: DashboardRow = {
  project_id: 1,
  project_name: 'Security services',
  datapoint_id: 3,
  datapoint_name: 'Contract A',
  goal_scope_complete: true,
  functional_unit: '1 contract',
  files: 1,
  activities: 4,
  matched: 4,
  reviewed: 1,
  to_review: 3,
  headline: { code: 'gwp100', name: 'GWP100', unit: 'kg CO2-eq', per_fu: 512_400, reference_unit: 'contract', flows: 4, counted: 1 },
  next_step: 'review',
}

const factor = { id: 1, code: 'S1', name: 'Grid', unit: 'kWh', geography: 'SG', source: 'SEFR' }
const mapping = (id: number, confidence: number, attention: Mapping['attention'] = []): Mapping => ({
  id,
  activity_id: id,
  status: 'suggested',
  no_suitable_factor: false,
  no_suggestion: false,
  changed_from_agent: false,
  reviewed_at: null,
  chosen: factor,
  confidence,
  attention,
  suggestions: [],
  unit: 'kWh',
  conversion: null,
  converted_quantity: 1,
})

function backend() {
  return fakeBackend({
    'GET /api/v1/datapoints/3/goal-scope': {
      goal: null,
      functional_unit: '1 contract',
      reference_amount: 1,
      reference_unit: 'contract',
      stages: ['Organisation', 'Contract'],
      cut_off_rule: null,
      time_period: null,
      geography: null,
      impact_categories: ['gwp100', 'ced_total', 'recipe_h_water_use'],
      complete: true,
      file_reference: null,
    },
    'GET /api/v1/datapoints/3/mappings?sort=activity': [
      mapping(1, 0.95),
      mapping(2, 0.92),
      mapping(3, 0.6, ['low_confidence']),
    ],
    'GET /api/v1/datapoints/3/interpretation?category=gwp100': {
      datapoint_id: 3,
      category: 'gwp100',
      unit: 'kg CO2-eq',
      total: 512_400,
      tier1: { stages: [], categories: [], cells: [] },
      tier2: { stages: [], categories: [], cells: [] },
      top_contributors: [
        { activity_id: 1, name: 'Office supplies', stage: 'Organisation', category: null, value: 771_300, share: 0.613 },
      ],
      missing: {},
      coverage: [],
    },
    'GET /api/v1/datapoints/3/files': [
      { id: 1, filename: 'Matrix.xlsx', layout: 'iso_matrix', sheet: 'ISO', uploaded_at: '2026-10-18T08:00:00Z', activities: 4 },
    ],
    'GET /api/v1/datapoints/3/runs/latest?kind=classify': null,
    'GET /api/v1/datapoints/3/runs/latest?kind=match': {
      id: 9, datapoint_id: 3, kind: 'match', status: 'succeeded', model: 'm', total: 4, processed: 4, tokens: 10,
      error: null, started_at: '2026-10-19T01:00:00Z', finished_at: '2026-10-19T01:05:00Z',
    },
    'GET /api/v1/datapoints/3/audit-log': [
      { id: 1, entity: 'ef_mapping', entity_id: 1, activity_id: 1, activity: 'A', action: 'accept', before: null, after: { chosen_factor: 'Grid' }, actor: 'researcher', at: '2026-10-19T02:00:00Z' },
      { id: 2, entity: 'ef_mapping', entity_id: 2, activity_id: 2, activity: 'B', action: 'batch_accept', before: null, after: { chosen_factor: 'Grid' }, actor: 'researcher', at: '2026-10-19T02:01:00Z' },
    ],
  })
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('OverviewPage', () => {
  it('says what to do next and shows the four steps, the largest sources and recent activity', async () => {
    backend()
    const go = vi.fn()
    render(<OverviewPage datapoint={DP} row={ROW} refreshKey={0} go={go} onViewActivity={() => {}} />)
    // 下一步：审核；两条是“常规”的（≥ 90%、没有别的问题）
    // 标题里的 & 单独包了一层（Amp），按整段文字找
    expect(
      await screen.findByText((_, el) => el?.tagName === 'DIV' && el.textContent === 'Continue with Match & review'),
    ).toBeInTheDocument()
    expect(
      await screen.findByText('3 suggested factors are waiting. 2 of them have high confidence and can be accepted together.'),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Open Match & review/ }))
    expect(go).toHaveBeenCalledWith('review')

    const goal = screen.getByRole('region', { name: 'Goal & Scope' })
    // 大字是阶段数（功能单位在页面标题下面）
    expect(await within(goal).findByText('2 stages')).toBeInTheDocument()
    expect(within(goal).getByText('3 impact categories')).toBeInTheDocument()
    const review = screen.getByRole('region', { name: 'Match & review' })
    expect(within(review).getByText('1 / 4')).toBeInTheDocument()
    expect(within(review).getByText('In progress')).toBeInTheDocument()
    // 结果：kg 太大 → 改用 t
    const results = screen.getByRole('region', { name: 'Results' })
    expect(within(results).getByText('512.4 t')).toBeInTheDocument()
    expect(within(results).getByText('CO2-eq per contract (partial)')).toBeInTheDocument()

    expect(await screen.findByText('Office supplies')).toBeInTheDocument()
    expect(screen.getByText('771.3')).toBeInTheDocument()
    // 最近操作：同一天的两次接受合成一条
    expect(await screen.findByText('You accepted 2 factors')).toBeInTheDocument()
    expect(screen.getByText('Agent suggested factors for 4 activities')).toBeInTheDocument()
  })

  it('lists every decision one by one in the full activity list', async () => {
    backend()
    render(<RecentActivity datapointId={3} full />)
    expect(await screen.findByText('Accepted: A → Grid')).toBeInTheDocument()
    expect(screen.getByText('Accepted: B → Grid')).toBeInTheDocument()
    expect(screen.getByText('Imported Matrix.xlsx, 4 activities')).toBeInTheDocument()
  })
})

describe('FactorsPage', () => {
  it('searches the factor library', async () => {
    fakeBackend({
      'GET /api/v1/factors?q=grid': [
        { id: 1, code: 'S0299', name: 'Grid electricity', unit: 'kWh', geography: 'SG', source: 'SEFR' },
        { id: 2, code: 'L001', name: 'Operating Margin Grid', unit: 'kWh', geography: 'SG', source: 'Literature / expert-derived' },
      ],
    })
    render(<FactorsPage />)
    const box = screen.getByRole('searchbox', { name: 'Search emission factors' })
    fireEvent.change(box, { target: { value: 'grid' } })
    fireEvent.keyDown(box, { key: 'Enter', code: 'Enter', keyCode: 13 })
    expect(await screen.findByText('Grid electricity')).toBeInTheDocument()
    expect(screen.getByText('S0299')).toBeInTheDocument()
    expect(screen.getAllByText('Singapore')).toHaveLength(2)
    expect(screen.getByText('Literature')).toBeInTheDocument()
  })
})
