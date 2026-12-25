import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ScenariosPanel from './ScenariosPanel'
import type { ResultFlow, Scenario, ScenarioList } from './api'
import { fakeBackend } from './testUtils'

// 结果页的 Scenarios 标签（减排情景）。数字是虚构的：现在 40，① 电少用 20% −2，② 通勤一半换成地铁 −3 → 35。

const flow = (id: number, name: string, category: string, value: number | null): ResultFlow => ({
  activity_id: id,
  name,
  flow_type: 'input',
  category,
  quantity: 1,
  unit: 'kWh',
  factor: null,
  conversion_factor: 1,
  converted_quantity: 1,
  impacts: { gwp100: value },
  missing: {},
})
const FLOWS = [
  flow(1, 'Electricity', 'Electricity (Office)', 10),
  flow(2, 'Car commute', 'Transport (Employee Commute)', 6),
  flow(3, 'Paper', 'Materials and equipment (Office)', null), // 没算进结果
]
const METRO = { id: 9, code: 'M1', name: 'Metro, passenger', unit: 'person*km', geography: 'SG', source: 'SEFR' }

const SCENARIO: Scenario = {
  id: 5,
  name: 'Cleaner commute and power',
  measures: [
    { target: { kind: 'category', category: 'Electricity' }, change: { kind: 'reduce', percent: 20 } },
    { target: { kind: 'activities', activity_ids: [2] }, change: { kind: 'switch', percent: 50, factor_id: 9 } },
  ],
  created_by: 'researcher',
  updated_at: null,
  results: [
    {
      code: 'gwp100',
      name: 'GWP100',
      unit: 'kg CO2-eq',
      baseline: 40,
      scenario: 35,
      change: -5,
      share: -0.125,
      measures: [
        { delta: -2, flows: 1, skipped: {} },
        { delta: -3, flows: 1, skipped: { unit_mismatch: 1 } },
      ],
    },
  ],
  factors: { 9: METRO },
  activities: { 2: 'Car commute' },
}
const LIST: ScenarioList = {
  datapoint_id: 3,
  targets: [
    { category: 'Electricity', flows: 1 },
    { category: 'Transport', flows: 1 },
  ],
  scenarios: [SCENARIO],
}

const panel = () => (
  <ScenariosPanel datapointId={3} category="gwp100" shortName="GWP100" scale={{ factor: 1, unit: 'kg CO2-eq' }} flows={FLOWS} />
)

afterEach(() => vi.unstubAllGlobals())

describe('ScenariosPanel', () => {
  it('shows now → with the measures, the saving of each measure and skipped flows', async () => {
    fakeBackend({ 'GET /api/v1/datapoints/3/scenarios': LIST })
    render(panel())
    expect(await screen.findAllByText('With these measures')).toHaveLength(2)
    expect(screen.getByText('−5 (−12.5%)')).toBeInTheDocument()
    const bars = screen.getByLabelText('Saving by measure')
    expect(within(bars).getByText('1 · Electricity −20%')).toBeInTheDocument()
    expect(within(bars).getByText('2 · Car commute → Metro, passenger (50%)')).toBeInTheDocument()
    expect(screen.getByText('Use 20% less')).toBeInTheDocument()
    expect(screen.getByText('→ Metro, passenger · SG')).toBeInTheDocument()
    expect(screen.getByText('1 skipped: unit differs')).toBeInTheDocument()
    expect(screen.getByText('2 measures · −12.5%')).toBeInTheDocument()
  })

  it('adds a measure after a preview and saves it to the scenario', async () => {
    const calls = fakeBackend({
      'GET /api/v1/datapoints/3/scenarios': LIST,
      'POST /api/v1/datapoints/3/scenarios/preview': {
        ...SCENARIO,
        results: [
          {
            ...SCENARIO.results[0],
            scenario: 34,
            measures: [...SCENARIO.results[0].measures, { delta: -1, flows: 1, skipped: {} }],
          },
        ],
      },
      'PUT /api/v1/scenarios/5': SCENARIO,
    })
    render(panel())
    fireEvent.click(await screen.findByRole('button', { name: '+ Add measure' }))
    const drawer = await screen.findByRole('dialog')
    fireEvent.mouseDown(within(drawer).getByRole('combobox', { name: 'Category' }))
    fireEvent.click(await screen.findByText('Transport · 1 flow'))
    expect(await within(drawer).findByText('1 flow, 6 kg CO2-eq now')).toBeInTheDocument()
    expect(await within(drawer).findByText(/35 → 34 kg CO2-eq/)).toBeInTheDocument()
    fireEvent.click(within(drawer).getByRole('button', { name: 'Add measure' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const put = calls.find((c) => c.method === 'PUT')!.body as { measures: unknown[] }
    expect(put.measures).toHaveLength(3)
    expect(put.measures[2]).toEqual({
      target: { kind: 'category', category: 'Transport' },
      change: { kind: 'reduce', percent: 20, factor_id: null },
    })
  })

  it('asks for results first when nothing is counted', async () => {
    fakeBackend({ 'GET /api/v1/datapoints/3/scenarios': { ...LIST, scenarios: [] } })
    render(<ScenariosPanel datapointId={3} category="gwp100" shortName="GWP100" scale={{ factor: 1, unit: 'kg' }} flows={[FLOWS[2]]} />)
    expect(await screen.findByText(/accept factors in Match/)).toBeInTheDocument()
  })
})
