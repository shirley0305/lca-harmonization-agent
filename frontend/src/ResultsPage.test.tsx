import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ResultsPage from './ResultsPage'
import type { ResultFlow, Results } from './api'
import { fakeBackend } from './testUtils'

const DP = { id: 3, project_id: 1, name: 'D1', goal_scope_complete: true }

const flow = (id: number, name: string, gwp: number | null, ced: number | null, extra: Partial<ResultFlow> = {}): ResultFlow => ({
  activity_id: id,
  name,
  flow_type: 'input',
  category: null,
  quantity: 10,
  unit: 'kWh',
  factor: { id: 1, code: 'F1', name: 'Grid electricity', unit: 'kWh', source: 'SEFR' },
  conversion_factor: 1,
  converted_quantity: 10,
  impacts: { gwp100: gwp, ced_total: ced },
  missing: {},
  ...extra,
})

const RESULTS: Results = {
  datapoint_id: 3,
  functional_unit: '1 m2 secured for one man-day',
  reference_amount: 1000,
  reference_unit: 'm2*man-day',
  categories: [
    {
      code: 'gwp100', method: 'IPCC 2021', name: 'GWP100', unit: 'kg CO2-eq', total: 4, per_fu: 0.004,
      coverage: { flows: 2, with_value: 1, share: 0.5, missing: { not_reviewed: 1 } },
    },
    {
      code: 'ced_total', method: 'CED', name: 'total', unit: 'MJ-eq', total: 98, per_fu: 0.098,
      coverage: { flows: 2, with_value: 1, share: 0.5, missing: { not_reviewed: 1 } },
    },
  ],
  stages: [
    {
      id: 1,
      name: 'Operations',
      totals: { gwp100: 0.004, ced_total: 0.098 },
      processes: [
        {
          id: 1,
          name: 'Ops',
          totals: { gwp100: 0.004, ced_total: 0.098 },
          flows: [
            flow(1, 'Electricity', 0.004, 0.098),
            flow(2, 'Laptop', null, null, { missing: { gwp100: 'not_reviewed', ced_total: 'not_reviewed' } }),
          ],
        },
      ],
    },
  ],
  warnings: ['matrix.xlsx: the file converts one service into 2500 functional units'],
}

// 解读面板（#19）、敏感性面板（S5）另有测试；这里只给最小的回答，免得报错
const emptyHotspot = { stages: ['Operations'], categories: [], cells: [] }
const interpretation = (category: string) => ({
  datapoint_id: 3, category, unit: '', total: 0, tier1: emptyHotspot, tier2: emptyHotspot,
  top_contributors: [], missing: {}, coverage: [],
})
const uncertainty = (category: string, low: number, high: number) => ({
  datapoint_id: 3, category, total: 0, low, median: 0, high, runs: 10000, histogram: [], flows: [],
  flows_defaulted: 0, default_score: 3, basic_factor: 1.05,
})
const INTERPRETATION = {
  'GET /api/v1/datapoints/3/interpretation?category=gwp100': interpretation('gwp100'),
  'GET /api/v1/datapoints/3/interpretation?category=ced_total': interpretation('ced_total'),
  // Reliability 标签（不确定性 + 数据质量 + 敏感性）另有测试
  'GET /api/v1/datapoints/3/sensitivity?category=gwp100&top=100': { datapoint_id: 3, category: 'gwp100', categories: [], flows: [] },
  'GET /api/v1/datapoints/3/uncertainty?category=gwp100': uncertainty('gwp100', 0.0031, 0.0052),
  'GET /api/v1/datapoints/3/uncertainty?category=ced_total': uncertainty('ced_total', 0.081, 0.12),
  'GET /api/v1/datapoints/3/data-quality?category=gwp100': {
    datapoint_id: 3, dimensions: [], activities: [], summary: null, note: 'Complete the goal and scope first.',
  },
}

afterEach(() => {
  vi.unstubAllGlobals()
})

// 页面上单位里的连字符是“不断行的连字符”（U+2011，man-day 不会拆到两行）；比较时当普通连字符
const plainHyphen = (text: string) => text.replace(/\u2011/g, '-').replace(/\s+/g, ' ').trim()

describe('ResultsPage', () => {
  it('shows no result instead of 0 when no flow is counted yet', async () => {
    const none = { flows: 2, with_value: 0, share: 0, missing: { not_matched: 2 } }
    const empty = { ...RESULTS, categories: RESULTS.categories.map((c) => ({ ...c, total: 0, per_fu: 0, coverage: none })) }
    fakeBackend({ 'GET /api/v1/datapoints/3/results': empty, ...INTERPRETATION })
    render(<ResultsPage datapoint={DP} />)
    expect(await screen.findByTestId('total-per-fu')).toHaveTextContent('—')
    expect(screen.getByText('No flows counted yet')).toBeInTheDocument()
  })

  it('shows the total per functional unit, coverage and why flows are not counted', async () => {
    fakeBackend({ 'GET /api/v1/datapoints/3/results': RESULTS, ...INTERPRETATION })
    render(<ResultsPage datapoint={DP} />)
    expect(await screen.findByTestId('total-per-fu')).toHaveTextContent('0.004')
    expect(screen.getByText('kg CO2-eq / m2 secured for one man-day', { normalizer: plainHyphen })).toBeInTheDocument()
    expect(screen.getByText('of 2 flows')).toBeInTheDocument() // 覆盖率：1 of 2
    expect(screen.getByText('Not counted yet')).toBeInTheDocument()
    expect(screen.getByText(/converts one service into 2500/)).toBeInTheDocument()
    // 不确定性（FR-34）：总量下面的 95% 范围
    expect(await screen.findByTestId('total-range')).toHaveTextContent('0.00310 to 0.00520')
    // Analysis 卡片三个标签
    expect(screen.getByText('Breakdown')).toBeInTheDocument()
    expect(screen.getByText('Raw data')).toBeInTheDocument()
    // 没有 go（单独测这一页）时，Resolve in Match & review → Raw data 的 “Not counted”（原 Completeness）
    fireEvent.click(screen.getByRole('button', { name: /Resolve in Match & review/ }))
    expect(await screen.findByText('Every flow has a GWP100 value.')).toBeInTheDocument()
    // Reliability 标签：数据质量 + 不确定性 + 换因子
    fireEvent.click(screen.getByText('Reliability'))
    expect(await screen.findByText('Complete the goal and scope first.')).toBeInTheDocument()
    // 清单在 Raw data 的 All flows：阶段 → 过程 → flow，算不出的标 “Not counted”，原因在悬停提示里
    fireEvent.click(screen.getByText('Raw data'))
    fireEvent.click(await screen.findByText('All 2 flows'))
    expect(await screen.findByText('Not counted')).toBeInTheDocument()
    fireEvent.mouseEnter(screen.getByText('Not counted'))
    expect(await screen.findByText('Not counted: not reviewed')).toBeInTheDocument()
    expect(screen.getByText('Operations')).toBeInTheDocument()
    expect(screen.getByText('Ops')).toBeInTheDocument()
    expect(screen.getByText('Electricity')).toBeInTheDocument()
  })

  it('does not repeat a process that has the same name as its stage', async () => {
    // 专家 Matrix 常见：阶段里只有一个过程，名字和阶段一样 → Raw data 只显示一层
    const same = {
      ...RESULTS,
      stages: [{ ...RESULTS.stages[0], processes: [{ ...RESULTS.stages[0].processes[0], name: 'Operations' }] }],
    }
    fakeBackend({ 'GET /api/v1/datapoints/3/results': same, ...INTERPRETATION })
    render(<ResultsPage datapoint={DP} />)
    fireEvent.click(await screen.findByText('Raw data'))
    expect(await screen.findByText('Laptop')).toBeInTheDocument()
    expect(screen.getAllByText('Operations')).toHaveLength(1)
  })

  it('goes to the review page from “Resolve in Match & review”', async () => {
    fakeBackend({ 'GET /api/v1/datapoints/3/results': RESULTS, ...INTERPRETATION })
    const go = vi.fn()
    render(<ResultsPage datapoint={DP} go={go} />)
    fireEvent.click(await screen.findByRole('button', { name: /Resolve in Match & review/ }))
    expect(go).toHaveBeenCalledWith('review')
  })

  it('switches the impact category', async () => {
    fakeBackend({ 'GET /api/v1/datapoints/3/results': RESULTS, ...INTERPRETATION })
    render(<ResultsPage datapoint={DP} />)
    await screen.findByTestId('total-per-fu')
    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Impact category' }))
    fireEvent.click(await screen.findByTitle('CED — total (MJ-eq)'))
    expect(screen.getByTestId('total-per-fu')).toHaveTextContent('0.098')
    expect(await screen.findByTestId('total-range')).toHaveTextContent('0.081 to 0.120')
    expect(screen.getByText('MJ-eq / m2 secured for one man-day', { normalizer: plainHyphen })).toBeInTheDocument()
  })

  it('says what to do when the goal and scope is not complete', async () => {
    fakeBackend({
      'GET /api/v1/datapoints/3/results': () => ({
        status: 409,
        body: { code: 'goal_scope_incomplete', message: 'Set the functional unit first.' },
      }),
    })
    render(<ResultsPage datapoint={DP} />)
    expect(await screen.findByText('Set the functional unit first.')).toBeInTheDocument()
  })

  it('asks for a datapoint when none is chosen', () => {
    render(<ResultsPage datapoint={null} />)
    expect(screen.getByText(/Create a project and a datapoint in the side bar/)).toBeInTheDocument()
  })
})
