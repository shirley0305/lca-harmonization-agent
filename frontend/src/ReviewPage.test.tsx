import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ReviewPage from './ReviewPage'
import type { Activity, Factor, Mapping } from './api'
import { fakeBackend } from './testUtils'

const DP = { id: 3, project_id: 1, name: 'D1', goal_scope_complete: true }

const activity = (id: number, name: string, unit: string): Activity => ({
  id,
  source_file_id: 1,
  source_row: id,
  name,
  quantity: 2,
  unit,
  std_quantity: 2,
  std_unit: unit,
  flow_type: 'input',
  category: null,
  stage: 'Operations',
  stage_id: 1,
  process_id: 1,
})

const GRID: Factor = { id: 11, code: 'S0001', name: 'Grid electricity', unit: 'kWh', geography: 'SG', source: 'SEFR' }
const MARKET: Factor = { id: 12, code: 'E00001', name: 'market for electricity', unit: 'kWh', geography: 'SG', source: 'ecoinvent' }
const PAPER: Factor = { id: 13, code: 'E00009', name: 'paper production', unit: 'kg', geography: 'RoW', source: 'ecoinvent' }

const mapping = (id: number, activityId: number, chosen: Factor, confidence: number): Mapping => ({
  id,
  activity_id: activityId,
  status: 'suggested',
  no_suitable_factor: false,
  no_suggestion: false,
  changed_from_agent: false,
  reviewed_at: null,
  chosen,
  confidence,
  attention: confidence < 0.9 ? ['low_confidence'] : [],
  suggestions: [{ rank: 1, confidence, reason: `reason for ${chosen.name}`, factor: chosen }],
  unit: chosen.unit,
  conversion: null,
  converted_quantity: 2,
})

const ACTIVITIES = [activity(1, 'Electricity', 'kWh'), activity(2, 'Paper', 'kg')]
const MAPPINGS = [mapping(101, 1, GRID, 0.6), mapping(102, 2, PAPER, 0.95)]

function backend(extra: Record<string, unknown> = {}) {
  return fakeBackend({
    'GET /api/v1/datapoints/3/activities': ACTIVITIES,
    'GET /api/v1/datapoints/3/mappings?sort=attention': MAPPINGS,
    'GET /api/v1/datapoints/3/audit-log': [],
    ...extra,
  })
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('ReviewPage', () => {
  it('shows each row with its factor, confidence and why it needs attention', async () => {
    backend()
    render(<ReviewPage datapoint={DP} />)
    expect(await screen.findByText('Grid electricity')).toBeInTheDocument()
    expect(screen.getByText('60%')).toBeInTheDocument()
    expect(screen.getByText(/Confidence below 90%/)).toBeInTheDocument()
    expect(screen.getByText('Electricity').closest('tr')).toHaveClass('review-attention')
    expect(screen.getByText('Paper').closest('tr')).not.toHaveClass('review-attention')

    fireEvent.click(screen.getByText('Needs attention (1)'))
    expect(screen.queryByText('Paper')).not.toBeInTheDocument()
  })

  it('accepts one row and says it was saved', async () => {
    const calls = backend({
      'PATCH /api/v1/mappings/102': () => ({
        status: 200,
        body: { ...MAPPINGS[1], status: 'approved', reviewed_at: '2026-10-18T12:00:00Z' },
      }),
    })
    render(<ReviewPage datapoint={DP} />)
    const row = (await screen.findByText('Paper')).closest('tr') as HTMLElement
    fireEvent.click(within(row).getByRole('button', { name: 'Accept' }))
    expect(await screen.findByText('Saved: Paper → paper production')).toBeInTheDocument()
    expect(within(row).getByText('Approved')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ action: 'accept' })
  })

  it('confirms the ticked rows together', async () => {
    const calls = backend({
      'POST /api/v1/datapoints/3/mappings/confirm': () => ({ status: 200, body: { confirmed: 2, skipped: [] } }),
    })
    render(<ReviewPage datapoint={DP} />)
    fireEvent.click(await screen.findByLabelText('Select Electricity'))
    fireEvent.click(screen.getByLabelText('Select Paper'))
    fireEvent.click(screen.getByRole('button', { name: /Confirm selected \(2\)/ }))
    expect(await screen.findByText('Confirmed 2 rows')).toBeInTheDocument()
    const post = calls.find((c) => c.method === 'POST')
    expect(post?.body).toEqual({ mapping_ids: [101, 102] })
  })

  it('changes a factor through the library search', async () => {
    const calls = backend({
      'GET /api/v1/factors?q=market%20electricity': [MARKET],
      'PATCH /api/v1/mappings/101': () => ({
        status: 200,
        body: { ...MAPPINGS[0], status: 'approved', chosen: MARKET, confidence: null, attention: [], changed_from_agent: true },
      }),
    })
    render(<ReviewPage datapoint={DP} />)
    const row = (await screen.findByText('Electricity')).closest('tr') as HTMLElement
    fireEvent.click(within(row).getByRole('button', { name: 'Change' }))
    const box = await screen.findByLabelText('Search the factor library')
    fireEvent.change(box, { target: { value: 'market electricity' } })
    fireEvent.keyDown(box, { key: 'Enter', code: 'Enter', keyCode: 13 })
    const result = (await screen.findByText('market for electricity')).closest('li') as HTMLElement
    fireEvent.click(within(result).getByRole('button', { name: 'Use this' }))
    expect(await screen.findByText('Saved: Electricity → market for electricity')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ action: 'choose', factor_id: 12 })
    await waitFor(() => expect(within(row).getByText('Changed')).toBeInTheDocument())
  })

  it('adds a unit conversion with its source when the factor uses another kind of unit', async () => {
    const DIESEL: Factor = { id: 14, code: 'E00010', name: 'diesel, burned', unit: 'MJ', geography: 'GLO', source: 'ecoinvent' }
    const row: Mapping = {
      ...mapping(103, 3, DIESEL, 0.95),
      unit: 'l',
      converted_quantity: null,
      attention: ['unit_mismatch'],
    }
    const calls = fakeBackend({
      'GET /api/v1/datapoints/3/activities': [activity(3, 'Diesel', 'l')],
      'GET /api/v1/datapoints/3/mappings?sort=attention': [row],
      'GET /api/v1/datapoints/3/audit-log': [],
      'PUT /api/v1/mappings/103/conversion': () => ({
        status: 200,
        body: {
          ...row,
          attention: [],
          converted_quantity: 72,
          conversion: { from_unit: 'l', to_unit: 'MJ', factor: 36, source: 'Datasheet', automatic: false },
        },
      }),
    })
    render(<ReviewPage datapoint={DP} />)
    expect(await screen.findByText(/add a conversion/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Add conversion' }))
    fireEvent.change(await screen.findByLabelText('Conversion factor'), { target: { value: '36' } })
    fireEvent.change(screen.getByLabelText('Source or assumption'), { target: { value: 'Datasheet' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Saved: 1 l = 36 MJ for Diesel')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({ factor: 36, source: 'Datasheet' })
    expect(screen.getByText('= 72 MJ')).toBeInTheDocument()
  })

  it('highlights the activity opened from the results page', async () => {
    backend()
    render(<ReviewPage datapoint={DP} focusActivityId={2} />)
    expect((await screen.findByText('Paper')).closest('tr')).toHaveClass('review-focus')
    expect(screen.getByText('Electricity').closest('tr')).not.toHaveClass('review-focus')
  })

  it('explains what to do when nothing has been matched yet', async () => {
    fakeBackend({
      'GET /api/v1/datapoints/3/activities': ACTIVITIES,
      'GET /api/v1/datapoints/3/mappings?sort=attention': [],
    })
    render(<ReviewPage datapoint={DP} />)
    expect(await screen.findByText(/No suggested factors yet/)).toBeInTheDocument()
  })
})
