import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import GoalScopePage from './GoalScopePage'
import { fakeBackend } from './testUtils'

const CATEGORIES = [
  { code: 'gwp100', method: 'IPCC 2021', name: 'climate change: GWP100', unit: 'kg CO2-eq' },
  { code: 'ced_total', method: 'CED', name: 'cumulative energy demand: total', unit: 'MJ-Eq' },
  { code: 'recipe_h_water_use', method: 'ReCiPe', name: 'water use', unit: 'm3' },
]

const EMPTY = {
  datapoint_id: 1,
  datapoint_name: 'L5',
  goal: null,
  functional_unit: null,
  reference_amount: null,
  reference_unit: null,
  stages: [],
  cut_off_rule: null,
  time_period: null,
  geography: null,
  impact_categories: [],
  complete: false,
  file_reference: null,
}

const SAVED = {
  ...EMPTY,
  functional_unit: '1 m2 secured for one man-day',
  reference_amount: 1000,
  reference_unit: 'm2*man-day',
  stages: ['Pre-engagement', 'Operations'],
  impact_categories: ['gwp100'],
  complete: true,
}

const URL = '/api/v1/datapoints/1/goal-scope'

function backend(goalScope: unknown, onPut?: (body: unknown) => { status: number; body: unknown }) {
  return fakeBackend({
    'GET /api/v1/impact-categories': CATEGORIES,
    [`GET ${URL}`]: goalScope,
    [`PUT ${URL}`]: onPut ?? ((body: unknown) => ({ status: 200, body: { ...SAVED, ...(body as object) } })),
  })
}

function type(label: RegExp | string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } })
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('GoalScopePage', () => {
  it('fills the form with what was saved before', async () => {
    backend(SAVED)
    render(<GoalScopePage datapointId={1} />)
    expect(await screen.findByDisplayValue('1 m2 secured for one man-day')).toBeInTheDocument()
    expect(screen.getByDisplayValue('Pre-engagement')).toBeInTheDocument()
    expect(screen.getByDisplayValue('Operations')).toBeInTheDocument()
  })

  it('preselects GWP100, CED and water use for a new datapoint', async () => {
    backend(EMPTY)
    render(<GoalScopePage datapointId={1} />)
    expect(await screen.findByText('climate change: GWP100 (kg CO2-eq)')).toBeInTheDocument()
    expect(screen.getByText('water use (m3)')).toBeInTheDocument()
  })

  it('does not save without a functional unit and reference flow', async () => {
    const calls = backend(EMPTY)
    render(<GoalScopePage datapointId={1} />)
    fireEvent.click(await screen.findByRole('button', { name: /Save goal and scope/ }))
    expect(await screen.findByText('Functional unit is required')).toBeInTheDocument()
    expect(screen.getByText('Reference flow amount is required')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
  })

  it('saves the stages in order as a list of names', async () => {
    const calls = backend(EMPTY)
    const onSaved = vi.fn()
    render(<GoalScopePage datapointId={1} onSaved={onSaved} />)
    await screen.findByRole('button', { name: /Save goal and scope/ })

    type('Functional unit', '1 m2 secured for one man-day')
    type('Reference flow amount', '1000')
    type('Unit', 'm2*man-day')
    fireEvent.click(screen.getByRole('button', { name: 'Add stage' }))
    type('Stage 1', 'Pre-engagement')
    fireEvent.click(screen.getByRole('button', { name: 'Add stage' }))
    type('Stage 2', 'Operations')
    fireEvent.click(screen.getByRole('button', { name: /Save goal and scope/ }))

    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    const put = calls.find((c) => c.method === 'PUT')!
    expect(put.body).toMatchObject({
      functional_unit: '1 m2 secured for one man-day',
      reference_amount: 1000,
      reference_unit: 'm2*man-day',
      stages: ['Pre-engagement', 'Operations'],
      impact_categories: ['gwp100', 'ced_total', 'recipe_h_water_use'],
    })
    expect(await screen.findByText(/Saved at/)).toBeInTheDocument()
  })

  it('saves without stages so they can come from the imported file', async () => {
    const calls = backend(EMPTY)
    render(<GoalScopePage datapointId={1} />)
    await screen.findByRole('button', { name: /Save goal and scope/ })
    type('Functional unit', '1 contract')
    type('Reference flow amount', '1')
    type('Unit', 'contract')
    fireEvent.click(screen.getByRole('button', { name: /Save goal and scope/ }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(calls.find((c) => c.method === 'PUT')?.body).toMatchObject({ stages: [] })
  })

  it('offers the conversion factor from the imported file as the reference amount', async () => {
    const calls = backend({
      ...SAVED,
      reference_amount: 1000,
      file_reference: { filename: 'matrix.xlsx', flow_name: 'Security service', conversion_factor: 2500 },
    })
    render(<GoalScopePage datapointId={1} />)
    expect(await screen.findByText(/matrix.xlsx: one Security service = 2,500 functional units/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Use this amount' }))
    fireEvent.click(screen.getByRole('button', { name: /Save goal and scope/ }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(calls.find((c) => c.method === 'PUT')?.body).toMatchObject({ reference_amount: 2500 })
  })

  it('shows the message from the backend when saving is refused', async () => {
    backend(SAVED, () => ({
      status: 422,
      body: { code: 'invalid_input', message: 'stages: stage names must be unique' },
    }))
    render(<GoalScopePage datapointId={1} />)
    fireEvent.click(await screen.findByRole('button', { name: /Save goal and scope/ }))
    expect(await screen.findByText('stages: stage names must be unique')).toBeInTheDocument()
  })

  // 12/15：全公司的阶段（Organisation …）提示设分摊；填两个数自动算份额并保存
  it('hints at an allocation for a company-wide stage and saves the two numbers', async () => {
    const calls = backend({ ...SAVED, stages: ['Contract', 'Organisation (company-wide)'], allocations: [] })
    render(<GoalScopePage datapointId={1} />)
    await screen.findByRole('button', { name: /Save goal and scope/ })
    expect(screen.getByText(/Looks like company-wide totals/)).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Set allocation' }))
    type('Allocation amount for stage 2', '25')
    type('Allocation total for stage 2', '1000')
    expect(await screen.findByLabelText('Allocation share for stage 2')).toHaveTextContent('2.5% counted')
    fireEvent.click(screen.getByRole('button', { name: /Save goal and scope/ }))

    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(calls.find((c) => c.method === 'PUT')?.body).toMatchObject({
      allocations: [{ stage: 'Organisation (company-wide)', amount: 25, total: 1000 }],
    })
  })
})
