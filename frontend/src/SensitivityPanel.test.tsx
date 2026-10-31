import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import SensitivityPanel from './SensitivityPanel'
import type { FlowSensitivity, Sensitivity } from './api'
import { fakeBackend } from './testUtils'

const factor = (id: number, name: string, unit = 'kWh') => ({ id, code: `F${id}`, name, unit, geography: 'SG', source: 'SEFR' })

const ELECTRICITY: FlowSensitivity = {
  activity_id: 7,
  name: 'Electricity (scrubber)',
  stage: 'Operations',
  quantity: 1200,
  unit: 'kWh',
  counted: true,
  swing: { gwp100: 0.145, ced_total: 0.017 },
  options: [
    {
      factor: factor(1, 'Singapore grid'),
      current: true,
      rank: 1,
      confidence: 0.95,
      conversion: 1,
      results: {
        gwp100: { flow_value: 0.5, total: 0.69, change: 0, missing: null },
        ced_total: { flow_value: 11.76, total: 14.22, change: 0, missing: null },
      },
    },
    {
      factor: factor(2, 'market for electricity, low voltage'),
      current: false,
      rank: 2,
      confidence: 0.6,
      conversion: 1,
      results: {
        gwp100: { flow_value: 0.6, total: 0.79, change: 0.145, missing: null },
        ced_total: { flow_value: 12, total: 14.46, change: 0.017, missing: null },
      },
    },
    {
      factor: factor(3, 'Electricity in MJ', 'MJ'),
      current: false,
      rank: 3,
      confidence: 0.4,
      conversion: 3.6,
      results: {
        gwp100: { flow_value: 0.43, total: 0.62, change: -0.099, missing: null },
        ced_total: { flow_value: null, total: null, change: null, missing: 'no_value' },
      },
    },
  ],
}

const DATA: Sensitivity = {
  datapoint_id: 3,
  category: 'gwp100',
  categories: [
    { code: 'gwp100', name: 'GWP100', unit: 'kg CO2-eq', total: 0.69 },
    { code: 'ced_total', name: 'total', unit: 'MJ-eq', total: 14.22 },
  ],
  flows: [ELECTRICITY],
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('SensitivityPanel', () => {
  it('says for each flow how much the total would change with another suggestion, and whether to check it', async () => {
    fakeBackend({ 'GET /api/v1/datapoints/3/sensitivity?category=gwp100': DATA })
    render(<SensitivityPanel datapointId={3} category="gwp100" shortName="GWP100" />)
    expect(await screen.findByText('Electricity (scrubber)')).toBeInTheDocument()
    expect(screen.getByText('Singapore grid')).toBeInTheDocument() // 现在用的因子
    // 只列变化最大的那个建议（#2 +14.5%，不列 #3 −9.9%）
    expect(screen.getByText('+14.5%')).toBeInTheDocument()
    expect(screen.queryByText('−9.9%')).not.toBeInTheDocument()
    expect(screen.getByText('with market for electricity, low voltage')).toBeInTheDocument()
    // ≥ 5% → 值得再看
    expect(screen.getByText('Worth checking')).toBeInTheDocument()
  })

  it('opens a flow to show every impact category and says why a value is missing', async () => {
    fakeBackend({
      'GET /api/v1/datapoints/3/sensitivity?category=gwp100': DATA,
      'GET /api/v1/datapoints/3/sensitivity/7': { ...ELECTRICITY, categories: DATA.categories },
    })
    render(<SensitivityPanel datapointId={3} category="gwp100" shortName="GWP100" />)
    fireEvent.click(await screen.findByText('Electricity (scrubber)'))
    expect((await screen.findAllByText('CED')).length).toBeGreaterThan(0)
    expect(screen.getByText('+1.7%')).toBeInTheDocument()
    expect(screen.getByText('can’t compare (factor has no value for this category)')).toBeInTheDocument()
    expect(screen.getAllByText('current').length).toBeGreaterThan(0)
  })

  it('explains what to do when nothing can be compared yet', async () => {
    fakeBackend({ 'GET /api/v1/datapoints/3/sensitivity?category=gwp100': { ...DATA, flows: [] } })
    render(<SensitivityPanel datapointId={3} category="gwp100" shortName="GWP100" />)
    expect(await screen.findByText(/No counted flow has other suggestions/)).toBeInTheDocument()
  })
})
