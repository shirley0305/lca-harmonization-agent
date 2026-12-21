import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import DashboardPage from './DashboardPage'
import type { DashboardRow } from './api'
import { fakeBackend } from './testUtils'
import { UserContext } from './user'

afterEach(() => {
  vi.unstubAllGlobals()
})

// 两个 datapoint：一个做到一半（还有待审的），一个刚建好
const ROWS: DashboardRow[] = [
  {
    project_id: 1,
    project_name: 'Services',
    datapoint_id: 3,
    datapoint_name: 'Contract A',
    goal_scope_complete: true,
    functional_unit: '1 m2 secured for one man-day',
    files: 1,
    activities: 10,
    matched: 8,
    reviewed: 6,
    to_review: 2,
    headline: {
      code: 'gwp100',
      name: 'climate change: GWP100',
      unit: 'kg CO2-eq',
      per_fu: 0.6888,
      reference_unit: 'm2*man-day',
      flows: 10,
      counted: 5,
    },
    next_step: 'review',
  },
  {
    project_id: 2,
    project_name: 'Other',
    datapoint_id: 7,
    datapoint_name: 'Contract B',
    goal_scope_complete: false,
    functional_unit: null,
    files: 0,
    activities: 0,
    matched: 0,
    reviewed: 0,
    to_review: 0,
    headline: null,
    next_step: 'goal_scope',
  },
]

describe('DashboardPage', () => {
  it('lists each datapoint with its four phases and headline result', async () => {
    fakeBackend({ 'GET /api/v1/dashboard': ROWS })
    const onOpen = vi.fn()
    render(<DashboardPage onOpen={onOpen} />)

    const a = (await screen.findByText('Contract A')).closest('tr') as HTMLElement
    expect(within(a).getByText('Set')).toBeInTheDocument()
    expect(within(a).getByText('10 activities')).toBeInTheDocument()
    expect(within(a).getByText('6 of 10 reviewed')).toBeInTheDocument()
    expect(within(a).getByText('2 to review · 2 not matched')).toBeInTheDocument()
    expect(within(a).getByText('0.6888')).toBeInTheDocument()
    expect(within(a).getByText(/kg CO2-eq \/ m2\*man-day/)).toBeInTheDocument()
    expect(within(a).getByText('GWP100 · 5 of 10 flows counted')).toBeInTheDocument()
    expect(within(a).getByRole('button', { name: 'Open Contract A' })).toHaveTextContent('Review factors →')

    const b = screen.getByText('Contract B').closest('tr') as HTMLElement
    expect(within(b).getByText('Not set')).toBeInTheDocument()
    expect(within(b).getByText('No activities')).toBeInTheDocument()
    expect(within(b).getByRole('button', { name: 'Open Contract B' })).toHaveTextContent('Set goal & scope →')

    fireEvent.click(within(a).getByRole('button', { name: 'Open Contract A' }))
    expect(onOpen).toHaveBeenCalledWith(ROWS[0], 2) // 审核页
  })

  it('does not show 0 as a result when no flow is counted yet', async () => {
    const row = { ...ROWS[0], reviewed: 0, headline: { ...ROWS[0].headline!, per_fu: 0, counted: 0 } }
    fakeBackend({ 'GET /api/v1/dashboard': [row] })
    render(<DashboardPage onOpen={vi.fn()} />)
    expect(await screen.findByText('Not counted yet')).toBeInTheDocument()
    expect(screen.getByText('GWP100 · 0 of 10 flows counted')).toBeInTheDocument()
    expect(screen.queryByText('0')).not.toBeInTheDocument()
  })

  it('says how to start when there are no datapoints', async () => {
    fakeBackend({ 'GET /api/v1/dashboard': [] })
    render(<DashboardPage onOpen={vi.fn()} />)
    expect(await screen.findByText(/No datapoints yet/)).toBeInTheDocument()
  })
})

describe('Deleting a study (12/15)', () => {
  const admin = { id: 1, name: 'admin', email: 'a@x.sg', role: 'admin' as const, must_change_password: false, is_active: true, last_login_at: null }

  it('lets an admin delete a study after typing its name', async () => {
    const onDeleted = vi.fn()
    const calls = fakeBackend({
      'GET /api/v1/dashboard': ROWS,
      'DELETE /api/v1/datapoints/3': { datapoint_id: 3, activities_deleted: 10 },
    })
    render(
      <UserContext.Provider value={{ user: admin, signOut: () => {}, updated: () => {} }}>
        <DashboardPage onOpen={() => {}} onDeleted={onDeleted} />
      </UserContext.Provider>,
    )
    fireEvent.click(await screen.findByRole('button', { name: 'More actions for Contract A' }))
    fireEvent.click(await screen.findByText('Delete study…'))
    const ok = await screen.findByRole('button', { name: 'Delete study' })
    expect(ok).toBeDisabled() // 名字没输对不能删
    fireEvent.change(screen.getByLabelText('Study name'), { target: { value: 'Contract A' } })
    expect(ok).toBeEnabled()
    fireEvent.click(ok)
    await waitFor(() => expect(onDeleted).toHaveBeenCalled())
    expect(calls.find((c) => c.method === 'DELETE')?.body).toEqual({ confirm_name: 'Contract A' })
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Open Contract A' })).not.toBeInTheDocument())
  })

  it('shows no Delete to researchers', async () => {
    fakeBackend({ 'GET /api/v1/dashboard': ROWS })
    render(<DashboardPage onOpen={() => {}} />)
    await screen.findByRole('button', { name: 'Open Contract A' })
    expect(screen.queryByRole('button', { name: 'More actions for Contract A' })).not.toBeInTheDocument()
  })
})

describe('App with the dashboard', () => {
  it('opens a datapoint from the dashboard at its next step', async () => {
    const calls = fakeBackend({
      'GET /api/v1/health': { status: 'ok' },
      'GET /api/v1/dashboard': ROWS,
      'GET /api/v1/projects': [
        { id: 1, name: 'Services', created_at: '2026-10-19T00:00:00Z', datapoint_count: 2 },
        { id: 2, name: 'Other', created_at: '2026-10-19T00:00:00Z', datapoint_count: 1 },
      ],
      'GET /api/v1/projects/1/datapoints': [
        { id: 5, project_id: 1, name: 'First', goal_scope_complete: false },
        { id: 3, project_id: 1, name: 'Contract A', goal_scope_complete: true },
      ],
      'GET /api/v1/projects/2/datapoints': [{ id: 7, project_id: 2, name: 'Contract B', goal_scope_complete: false }],
      'GET /api/v1/datapoints/3/mappings': [],
      'GET /api/v1/datapoints/3/audit-log': [],
      'GET /api/v1/datapoints/7/goal-scope': {
        functional_unit: null,
        reference_amount: null,
        reference_unit: null,
        stages: [],
        impact_categories: [],
        complete: false,
      },
      'GET /api/v1/impact-categories': [],
    })
    render(<App />)
    fireEvent.click(screen.getByRole('button', { name: 'All studies' }))
    const b = (await screen.findByText('Contract B')).closest('tr') as HTMLElement
    fireEvent.click(within(b).getByRole('button', { name: 'Open Contract B' }))
    // 切到另一个项目、选中 Contract B，打开 Goal & Scope
    await waitFor(() =>
      expect(calls.some((c) => c.url === '/api/v1/datapoints/7/goal-scope')).toBe(true),
    )

    // 回到 Dashboard，打开同一项目里的 Contract A（不是默认的第一个）→ 审核页
    fireEvent.click(screen.getByRole('button', { name: 'All studies' }))
    const a = (await screen.findAllByText('Contract A'))[0].closest('tr') as HTMLElement
    fireEvent.click(within(a).getByRole('button', { name: 'Open Contract A' }))
    await waitFor(() => expect(calls.some((c) => c.url.startsWith('/api/v1/datapoints/3/mappings'))).toBe(true))
  })
})
