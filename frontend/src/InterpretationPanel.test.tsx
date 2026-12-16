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
  ghg: {
    stages: ['Preparation', 'Operations'],
    categories: ['Scope 2 · Purchased electricity', 'Scope 3 · 7 Employee commuting'],
    cells: [
      { stage: 'Operations', category: 'Scope 2 · Purchased electricity', value: 6 },
      { stage: 'Operations', category: 'Scope 3 · 7 Employee commuting', value: 3 },
      { stage: 'Preparation', category: 'Scope 3 · 7 Employee commuting', value: 1 },
    ],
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
  it('shows the hotspot table by stage and category and the share of each category', async () => {
    fakeBackend({ 'GET /api/v1/datapoints/3/interpretation?category=gwp100': DATA })
    render(<InterpretationPanel datapointId={3} category="gwp100" shortName="GWP100" show="hotspots" />)
    expect(await screen.findByText('GWP100 · kg CO2-eq / FU')).toBeInTheDocument()
    const row = screen.getAllByText('Electricity')[0].closest('tr') as HTMLElement
    expect(row).toHaveTextContent('6')
    expect(row).toHaveTextContent('60%')
    expect(screen.getByText('Share by category')).toBeInTheDocument()
    fireEvent.click(screen.getByText('Category and use'))
    // Tier 2 的类别显示成短写法：热点表的行 + 占比图例
    expect(screen.getAllByText('Electricity · Office')).toHaveLength(2)
  })

  it('shows the hotspots and the top contributors together on the Breakdown tab, without repeating the shares', async () => {
    fakeBackend({ 'GET /api/v1/datapoints/3/interpretation?category=gwp100': DATA })
    render(<InterpretationPanel datapointId={3} category="gwp100" shortName="GWP100" show="breakdown" />)
    expect(await screen.findByText('GWP100 · kg CO2-eq / FU')).toBeInTheDocument()
    expect(screen.getByText(/Top contributors/)).toBeInTheDocument()
    expect(screen.queryByText('Share by category')).not.toBeInTheDocument() // 热点表的 Total 列已有占比
  })

  it('groups the hotspots by GHG scope, with the Scope 1 / 2 / 3 totals', async () => {
    fakeBackend({ 'GET /api/v1/datapoints/3/interpretation?category=gwp100': DATA })
    render(<InterpretationPanel datapointId={3} category="gwp100" shortName="GWP100" show="breakdown" />)
    fireEvent.click(await screen.findByText('GHG scope'))
    expect(screen.getByRole('columnheader', { name: 'GHG scope' })).toBeInTheDocument()
    expect(screen.getByText('Scope 3 · 7 Employee commuting')).toBeInTheDocument()
    const totals = screen.getByRole('group', { name: 'Totals by GHG scope' })
    expect(totals).toHaveTextContent('Scope 1 · direct (own fuel, refrigerant)0%') // 没有 Scope 1
    expect(totals).toHaveTextContent('Scope 2 · purchased electricity60%')
    expect(totals).toHaveTextContent('Scope 3 · value chain40%')
  })

  it('lists the top contributors, linking to the review page', async () => {
    fakeBackend({ 'GET /api/v1/datapoints/3/interpretation?category=gwp100': DATA })
    const onOpenFlow = vi.fn()
    render(<InterpretationPanel datapointId={3} category="gwp100" shortName="GWP100" onOpenFlow={onOpenFlow} show="contributors" />)
    expect(await screen.findByText('Top contributors')).toBeInTheDocument()
    fireEvent.click(screen.getByText('Grid electricity use'))
    expect(onOpenFlow).toHaveBeenCalledWith(1, 'review')
    expect(screen.queryByText('Share by category')).not.toBeInTheDocument()
  })

  it('lists the flows that are not counted, linking to where to fix them', async () => {
    fakeBackend({ 'GET /api/v1/datapoints/3/interpretation?category=gwp100': DATA })
    const onOpenFlow = vi.fn()
    render(<InterpretationPanel datapointId={3} category="gwp100" shortName="GWP100" onOpenFlow={onOpenFlow} show="completeness" />)
    expect(await screen.findByText(/GWP100 · 2 of 4 flows \(50%\)/)).toBeInTheDocument()
    expect(screen.getByText('1 not reviewed')).toBeInTheDocument()
    // 悬停提示点了会去哪一页
    const laptop = screen.getByText('Laptop')
    fireEvent.mouseEnter(laptop)
    expect(await screen.findByText('Open in Match & review →')).toBeInTheDocument()
    fireEvent.click(laptop)
    expect(onOpenFlow).toHaveBeenCalledWith(2, 'review')
    fireEvent.click(screen.getByText('Mystery flow'))
    expect(onOpenFlow).toHaveBeenCalledWith(5, 'review') // 12/16：没匹配的也去 Match & review
    expect(screen.queryByText('Top contributors')).not.toBeInTheDocument()
  })
})
