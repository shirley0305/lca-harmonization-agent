import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import FactorsPage from './FactorsPage'
import { fakeBackend } from './testUtils'

// 12/15：Emission factors 页——按来源筛选、加因子（不能修改）
const SOURCES = [
  { name: 'Literature / expert-derived', factors: 38 },
  { name: 'SEFR', factors: 319 },
]
const ADDED = { id: 9, code: 'M0001', name: 'Supplier PCF: office chair', unit: 'unit', geography: null, source: 'Researcher-entered' }

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('FactorsPage', () => {
  it('lists the sources in the library and filters by one without a search word', async () => {
    const calls = fakeBackend({
      'GET /api/v1/factor-sources': SOURCES,
      'GET /api/v1/factors?q=&source=SEFR': [{ id: 1, code: 'S0001', name: 'Grid electricity', unit: 'kWh', geography: 'SG', source: 'SEFR' }],
    })
    render(<FactorsPage />)
    fireEvent.click(await screen.findByText('SEFR 319'))
    expect(await screen.findByText('Grid electricity')).toBeInTheDocument()
    expect(calls.some((c) => c.url === '/api/v1/factors?q=&source=SEFR')).toBe(true)
  })

  it('adds a factor to the library and shows it under Researcher-entered', async () => {
    const calls = fakeBackend({
      'GET /api/v1/factor-sources': SOURCES,
      'POST /api/v1/factors': { status: 201, body: ADDED },
      'GET /api/v1/factors?q=&source=Researcher-entered': [ADDED],
    })
    render(<FactorsPage />)
    fireEvent.click(await screen.findByRole('button', { name: /Add a factor/ }))
    fireEvent.change(screen.getByLabelText('Factor name'), { target: { value: ADDED.name } })
    fireEvent.change(screen.getByLabelText('GWP100'), { target: { value: '12.5' } })
    fireEvent.change(screen.getByLabelText('Source of the value'), { target: { value: 'Supplier report, 2025' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))

    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    expect(calls.find((c) => c.method === 'POST')?.body).toMatchObject({
      name: ADDED.name,
      values: { gwp100: 12.5 },
      reference: 'Supplier report, 2025',
    })
    expect(await screen.findByText('M0001')).toBeInTheDocument()
  })
})
