import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import InterpretationPanel from './InterpretationPanel'
import type { Interpretation } from './api'
import { fakeBackend } from './testUtils'

const DATA: Interpretation = {
  datapoint_id: 3,
  category: 'gwp100',
  unit: 'kg CO2-eq',
  total: 10,
  tier1: {
    stages: ['Preparation', 'Operations'],
    categories: ['Electricity', 'Transport'],
    cells: [
      { stage: 'Operations', category: 'Electricity', value: 6 },
      { stage: 'Operations', category: 'Transport', value: 3 },
      { stage: 'Preparation', category: 'Transport', value: 1 },
    ],
  },
  tier2: {
    stages: ['Preparation', 'Operations'],
    categories: ['Electricity (Office)'],
    cells: [{ stage: 'Operations', category: 'Electricity (Office)', value: 10 }],
  },
  top_contributors: [
    { activity_id: 1, name: 'Grid electricity use', stage: 'Operations', category: 'Electricity (Office)', value: 6, share: 0.6 },
  ],
  missing: {
    not_reviewed: [{ activity_id: 2, name: 'Laptop', stage: 'Operations' }],
    not_matched: [{ activity_id: 5, name: 'Mystery flow', stage: 'No stage' }],
  },
  coverage: [
    { code: 'gwp100', name: 'GWP100', unit: 'kg CO2-eq', coverage: { flows: 4, with_value: 2, share: 0.5, missing: {} } },
  ],
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('InterpretationPanel', () => {
  it('shows the hotspot table by stage and category with totals', async () => {
    fakeBackend({ 'GET /api/v1/datapoints/3/interpretation?category=gwp100': DATA })
    render(<InterpretationPanel datapointId={3} category="gwp100" shortName="GWP100" />)
    expect(await screen.findByText('Hotspots — GWP100 by stage and category')).toBeInTheDocument()
    const row = screen.getByText('Electricity', { selector: 'td' }).closest('tr') as HTMLElement
    expect(row).toHaveTextContent('6')
    expect(row).toHaveTextContent('60%')
    expect(screen.getByText('Total (kg CO2-eq / FU)')).toBeInTheDocument()
    fireEvent.click(screen.getByText('Tier 2'))
    // 热点表的行 + 贡献表里那条 flow 的类别
    expect(screen.getAllByText('Electricity (Office)', { selector: 'td' })).toHaveLength(2)
  })

  it('lists top contributors and the flows that are not counted, linking to where to fix them', async () => {
    fakeBackend({ 'GET /api/v1/datapoints/3/interpretation?category=gwp100': DATA })
    const onOpenFlow = vi.fn()
    render(<InterpretationPanel datapointId={3} category="gwp100" shortName="GWP100" onOpenFlow={onOpenFlow} />)
    expect(await screen.findByText('Grid electricity use')).toBeInTheDocument()
    expect(screen.getByText(/GWP100: 2 of 4 flows \(50%\)/)).toBeInTheDocument()
    expect(screen.getByText('1 not reviewed')).toBeInTheDocument()
    fireEvent.click(screen.getByText('Laptop'))
    expect(onOpenFlow).toHaveBeenCalledWith(2, 'review')
    fireEvent.click(screen.getByText('Mystery flow'))
    expect(onOpenFlow).toHaveBeenCalledWith(5, 'upload')
  })
})
