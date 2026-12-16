import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ReliabilityPanel from './ReliabilityPanel'
import type { ActivityQuality, DataQuality, DqrDimension, DqrRating, FlowSensitivity, Uncertainty } from './api'
import { fakeBackend } from './testUtils'

// 结果页的 Reliability 标签：不确定性（FR-34）+ 数据质量（S1）+ 换因子（S5）一张表。数字是虚构的
// （同后端 test_uncertainty：每功能单位 Electricity 5、Laptop 20、Commute 5、Stationery 10，共 40）。

const DIMS: DqrDimension[] = ['technological', 'temporal', 'geographical', 'completeness', 'reliability']
const rule = (score: number | null): DqrRating => ({
  score,
  reason: `rule reason ${score}`,
  by: 'rule',
  suggested_score: score,
  suggested_reason: `rule reason ${score}`,
})
const flow = (id: number, name: string, share: number | null, scores: (number | null)[]): ActivityQuality => ({
  activity_id: id,
  name,
  stage: 'Operations',
  factor: `factor ${id}`,
  factor_geography: 'SG',
  impact: share === null ? null : share * 40,
  share,
  ratings: Object.fromEntries(DIMS.map((d, i) => [d, rule(scores[i])])) as Record<DqrDimension, DqrRating>,
})

const QUALITY: DataQuality = {
  datapoint_id: 3,
  dimensions: DIMS,
  activities: [
    flow(1, 'Electricity', 0.125, [2, 1, 1, 2, 2]),
    flow(2, 'Laptop', 0.5, [3, 1, 4, 2, 2]),
    flow(3, 'Commute', 0.125, [3, 1, 3, 2, 4]),
    flow(4, 'Stationery', 0.25, [4, 1, 1, 2, 2]),
    flow(5, 'Paper', null, [null, null, null, 2, 2]), // 没算进结果：不列出
  ],
  summary: {
    category: 'gwp100',
    dimensions: {
      technological: { score: 3.125, flows: 4 },
      temporal: { score: 1, flows: 4 },
      geographical: { score: 2.75, flows: 4 },
      completeness: { score: 2, flows: 4 },
      reliability: { score: 2.25, flows: 4 },
    },
  },
  note: null,
}

const spread = (id: number, name: string, share: number, s: number) => ({
  activity_id: id,
  name,
  value: share * 40,
  share,
  scores: {} as Record<DqrDimension, number | null>,
  spread_share: s,
})
const UNCERTAINTY: Uncertainty = {
  datapoint_id: 3,
  category: 'gwp100',
  total: 40,
  low: 34.6,
  median: 40.1,
  high: 47.9,
  runs: 10000,
  histogram: [
    { low: 33, high: 38, runs: 2000 },
    { low: 38, high: 43, runs: 5000 },
    { low: 43, high: 48, runs: 2900 },
  ],
  flows: [
    spread(4, 'Stationery', 0.25, 0.51),
    spread(2, 'Laptop', 0.5, 0.45),
    spread(3, 'Commute', 0.125, 0.03),
    spread(1, 'Electricity', 0.125, 0.01),
  ],
  flows_defaulted: 0,
  default_score: 3,
  basic_factor: 1.05,
}

// 换因子：Laptop 换成第 2 个建议，总量 +8.2%
const swap: FlowSensitivity = {
  activity_id: 2,
  name: 'Laptop',
  stage: 'Operations',
  quantity: 1,
  unit: 'unit',
  counted: true,
  swing: { gwp100: 0.082 },
  options: [
    {
      factor: { id: 1, code: 'F1', name: 'laptop', unit: 'unit', geography: 'GLO', source: 'ecoinvent' },
      current: true,
      rank: 1,
      confidence: 0.9,
      conversion: 1,
      results: { gwp100: { flow_value: 20, total: 40, change: 0, missing: null } },
    },
    {
      factor: { id: 2, code: 'F2', name: 'notebook', unit: 'unit', geography: 'GLO', source: 'ecoinvent' },
      current: false,
      rank: 2,
      confidence: 0.5,
      conversion: 1,
      results: { gwp100: { flow_value: 23.3, total: 43.3, change: 0.082, missing: null } },
    },
  ],
}

const ROUTES = {
  'GET /api/v1/datapoints/3/data-quality?category=gwp100': QUALITY,
  'GET /api/v1/datapoints/3/sensitivity?category=gwp100&top=100': {
    datapoint_id: 3,
    category: 'gwp100',
    categories: [{ code: 'gwp100', name: 'GWP100', unit: 'kg CO2-eq', total: 40 }],
    flows: [swap],
  },
}

afterEach(() => {
  vi.unstubAllGlobals()
})

const show = (u: Uncertainty | null = UNCERTAINTY, onSaved = vi.fn()) => {
  render(
    <ReliabilityPanel
      datapointId={3}
      category="gwp100"
      shortName="GWP100"
      scale={{ factor: 1, unit: 'kg CO2-eq' }}
      uncertainty={u}
      uncertaintyError={null}
      onSaved={onSaved}
    />,
  )
  return onSaved
}
// 名字在结论里也出现一次：取表格里的那个
const inTable = async (name: string) => (await screen.findAllByText(name)).find((el) => el.closest('td'))!
const rowNames = () =>
  screen
    .getAllByRole('row')
    .slice(1)
    .map((r) => r.querySelector('td a')?.textContent)

describe('ReliabilityPanel', () => {
  it('sums up the range, the data quality and the factor choice', async () => {
    fakeBackend(ROUTES)
    show()
    expect(await screen.findByTestId('uncertainty-range')).toHaveTextContent('34.6 to 47.9 kg CO2-eq')
    expect(document.body.textContent).toMatch(/−14% \/ \+20% · Show distribution/) // 相对算出的 40
    expect(screen.getByText('2.2')).toBeInTheDocument() // 5 个维度加权分的平均：(3.125 + 1 + 2.75 + 2 + 2.25) / 5 = 2.225
    expect(screen.getByText(/4 of 4 rated/)).toBeInTheDocument()
    expect(await screen.findAllByText('+8.2%')).not.toHaveLength(0) // 换因子的最大变化（卡片 + 表里）
  })

  it('says which flow widens the range most and why', async () => {
    fakeBackend(ROUTES)
    show()
    const note = await screen.findByRole('note')
    expect(note).toHaveTextContent('Stationery causes most of the range width (51%)')
    expect(note).toHaveTextContent('it is 25% of the result and its weakest score is technological 4')
  })

  it('lists counted flows by their share of the spread, with scores and the other-factor change', async () => {
    fakeBackend(ROUTES)
    show()
    await inTable('Stationery')
    expect(rowNames()).toEqual(['Stationery', 'Laptop', 'Commute', 'Electricity']) // Paper 没算进结果
    const laptop = screen.getAllByRole('row').find((r) => r.textContent?.includes('Laptop'))!
    expect(within(laptop).getByText('50%')).toBeInTheDocument()
    expect(within(laptop).getByText('45%')).toBeInTheDocument()
    expect(within(laptop).getByText('+8.2%')).toBeInTheDocument()
    expect(within(laptop).getByText('4')).toBeInTheDocument() // 地域 4 分
  })

  it('shows the distribution of the simulated totals on request', async () => {
    fakeBackend(ROUTES)
    show()
    fireEvent.click(await screen.findByText('Show distribution'))
    expect(screen.getByRole('figure', { name: 'Distribution of simulated totals' })).toBeInTheDocument()
    expect(screen.getByText(/10,000 simulated runs/)).toBeInTheDocument()
  })

  it('reloads after a score is changed', async () => {
    const calls = fakeBackend({
      ...ROUTES,
      'PUT /api/v1/activities/4/data-quality': () => ({ status: 200, body: QUALITY.activities[3] }),
    })
    const onSaved = show()
    fireEvent.click(await inTable('Stationery'))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(within(dialog).getByLabelText('Technological')).getByText('2'))
    fireEvent.change(within(dialog).getByLabelText('Reason for Technological'), { target: { value: 'Supplier invoices' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalled()) // 结果页重新算范围
    await waitFor(() => expect(calls.filter((c) => c.url.includes('data-quality') && c.method === 'GET')).toHaveLength(2))
  })

  it('lists the ten largest flows first', async () => {
    const many = Array.from({ length: 12 }, (_, i) => flow(10 + i, `Flow ${i + 1}`, (12 - i) / 100, [2, 1, 1, 2, 2]))
    fakeBackend({ ...ROUTES, 'GET /api/v1/datapoints/3/data-quality?category=gwp100': { ...QUALITY, activities: many } })
    show(null)
    await screen.findByText('Flow 1')
    expect(rowNames()).toHaveLength(10)
    fireEvent.click(screen.getByText(/Show all 12 counted flows/))
    expect(rowNames()).toHaveLength(12)
  })

  it('says what is missing when the goal and scope is incomplete', async () => {
    fakeBackend({
      ...ROUTES,
      'GET /api/v1/datapoints/3/data-quality?category=gwp100': { ...QUALITY, summary: null, note: 'Complete the goal and scope first.' },
    })
    show(null)
    expect(await screen.findByText('Complete the goal and scope first.')).toBeInTheDocument()
  })
})
