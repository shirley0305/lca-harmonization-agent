import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import DerivationDrawer from './DerivationDrawer'
import type { Activity, Derivation, DerivationStep } from './api'
import { fakeBackend } from './testUtils'

const ACTIVITY = {
  id: 7, source_file_id: 1, source_row: 12, name: 'Electricity (Laptop)', quantity: 3.12, unit: 'kWh',
  std_quantity: 3.12, std_unit: 'kWh', flow_type: 'input', category: null, stage: 'Pre-engagement', stage_id: 1, process_id: 1,
} as Activity

const step = (cell: string, extra: Partial<DerivationStep>): DerivationStep => ({
  cell, label: cell, value: 1, original: 1, text: null, unit: '', kind: 'company', source: '', note: '',
  formula: null, expression: null, editable: true, changed: false, change_note: null, changed_by: null, changed_at: null,
  ...extra,
})

const DERIVATION: Derivation = {
  activity_id: 7, available: true, reason: null, sheet: 'Clean (C1)', cell: 'L12', formula: '=H4*H10*H11*H12',
  expression: 'Laptop × Power rating (kW) × Load factor × Operating hours for this stage',
  quantity: 3.12, original_quantity: 3.12, unit: 'kWh',
  steps: [
    step('H4', { label: 'Laptop', value: 2, original: 2, unit: 'unit', source: 'Provided by company' }),
    step('H7', { label: 'Operating hours', value: 40, original: 40, unit: 'hours', kind: 'assumption', source: 'A*STAR assumption' }),
    step('H10', { label: 'Power rating (kW)', value: 0.065, kind: 'calculated', formula: '=H9*0.001', expression: 'Power rating × 0.001', editable: false }),
  ],
}
const URL = 'GET /api/v1/activities/7/derivation'

afterEach(() => vi.unstubAllGlobals())

describe('DerivationDrawer', () => {
  it('shows the formula in words and where each value comes from', async () => {
    fakeBackend({ [URL]: DERIVATION })
    render(<DerivationDrawer activity={ACTIVITY} onClose={() => {}} />)
    expect(await screen.findByText(DERIVATION.expression!)).toBeInTheDocument()
    expect(screen.getByText(/cell L12 of “Clean \(C1\)”/)).toBeInTheDocument()
    expect(screen.getByText('Assumption · 1')).toBeInTheDocument()
    expect(screen.getByText('Company · 1')).toBeInTheDocument()
    const calc = screen.getByTestId('step-H10')
    expect(within(calc).getByText(/Power rating × 0.001/)).toBeInTheDocument()
    expect(within(calc).queryByRole('button')).not.toBeInTheDocument() // 公式格不能改
  })

  it('changes an assumption with a note and recalculates', async () => {
    const after: Derivation = {
      ...DERIVATION,
      quantity: 1.56,
      steps: DERIVATION.steps.map((s) =>
        s.cell === 'H7' ? { ...s, value: 20, changed: true, change_note: 'Bidding took 20 hours', changed_by: 'Shirley', changed_at: '2026-11-02T08:00:00Z' } : s,
      ),
    }
    const calls = fakeBackend({
      [URL]: DERIVATION,
      'PUT /api/v1/activities/7/derivation/H7': {
        derivation: after,
        changed: [
          { activity_id: 7, name: 'Electricity (Laptop)', before: 3.12, after: 1.56 },
          { activity_id: 6, name: 'Laptop', before: 0.0077, after: 0.0038 },
        ],
      },
    })
    const onChanged = vi.fn()
    render(<DerivationDrawer activity={ACTIVITY} onClose={() => {}} onChanged={onChanged} />)
    const row = await screen.findByTestId('step-H7')
    fireEvent.click(within(row).getByRole('button', { name: 'Change' }))
    fireEvent.change(await screen.findByLabelText('New value'), { target: { value: '20' } })
    const save = screen.getByRole('button', { name: 'Save' })
    expect(save).toBeDisabled() // 还没写理由
    fireEvent.change(screen.getByLabelText('Why it changes'), { target: { value: 'Bidding took 20 hours' } })
    fireEvent.click(save)
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
    expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({ value: 20, note: 'Bidding took 20 hours' })
    expect(await screen.findByText('3.12 in the file')).toBeInTheDocument()
    expect(screen.getByText(/Changed: “Bidding took 20 hours” — Shirley/)).toBeInTheDocument()
    expect(within(screen.getByTestId('step-H7')).getByRole('button', { name: 'Reset' })).toBeInTheDocument()
  })

  it('explains when an activity has no derivation', async () => {
    fakeBackend({ [URL]: { ...DERIVATION, available: false, reason: 'Only activities imported from a calculation sheet keep how their quantity was worked out.', steps: [] } })
    render(<DerivationDrawer activity={ACTIVITY} onClose={() => {}} />)
    expect(await screen.findByText(/Only activities imported from a calculation sheet/)).toBeInTheDocument()
  })
})
