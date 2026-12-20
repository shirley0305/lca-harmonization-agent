import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { fakeBackend } from './testUtils'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('App', () => {
  it('lists the four LCA steps in the side bar and opens each one', async () => {
    fakeBackend({ 'GET /api/v1/health': { status: 'ok' }, 'GET /api/v1/projects': [] })
    render(<App />)
    const nav = screen.getByRole('navigation', { name: 'LCA steps' })
    for (const step of ['Goal & Scope', 'Inventory', 'Match & review', 'Results']) {
      expect(within(nav).getByText(step)).toBeInTheDocument()
    }
    // 打开时是研究总览
    expect(screen.getByRole('heading', { name: 'Overview' })).toBeInTheDocument()
    fireEvent.click(within(nav).getByText('Goal & Scope'))
    expect(screen.getByRole('heading', { name: 'Goal & Scope' })).toBeInTheDocument()
    fireEvent.click(within(nav).getByText('Match & review'))
    expect(screen.getByRole('heading', { name: 'Match & review' })).toBeInTheDocument()
  })

  it('opens the library pages and the guide', async () => {
    fakeBackend({ 'GET /api/v1/health': { status: 'ok' }, 'GET /api/v1/projects': [] })
    render(<App />)
    fireEvent.click(screen.getByRole('button', { name: 'Emission factors' }))
    expect(screen.getByRole('heading', { name: 'Emission factors' })).toBeInTheDocument()
    // 10/31：顶栏不再有搜索、最近操作按钮（和侧栏、Overview 重复）
    expect(screen.queryByRole('button', { name: 'Search the emission factor library' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Recent activity' })).not.toBeInTheDocument()
    // Guide：当前这一页的说明
    fireEvent.click(screen.getByRole('button', { name: 'Guide' }))
    expect(await screen.findByText('How to use it')).toBeInTheDocument()
    expect(screen.getByText(/type a code such as S0299/)).toBeInTheDocument()
  })

  it('opens AI evaluation from the sidebar with its guide', async () => {
    fakeBackend({
      'GET /api/v1/health': { status: 'ok' },
      'GET /api/v1/projects': [],
      'GET /api/v1/ai-evaluation': { model: null, calibration: null, badcases: null, harmonization: null, run_costs: null, memory: null },
    })
    render(<App />)
    fireEvent.click(screen.getByRole('button', { name: 'AI evaluation' }))
    expect(screen.getByRole('heading', { name: 'AI evaluation' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Guide' }))
    expect(await screen.findByText(/overconfident bands \(amber\)/)).toBeInTheDocument()
  })

  it('says nothing about the backend while it is reachable', async () => {
    const calls = fakeBackend({ 'GET /api/v1/health': { status: 'ok' }, 'GET /api/v1/projects': [] })
    render(<App />)
    await waitFor(() => expect(calls.some((c) => c.url === '/api/v1/health')).toBe(true))
    expect(screen.queryByText(/Backend/)).not.toBeInTheDocument()
  })

  it('shows an error when the backend is not reachable', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('connection refused'))))
    render(<App />)
    expect(await screen.findByText(/Backend not reachable —/)).toBeInTheDocument()
  })

  it('asks for a study before showing a step', async () => {
    fakeBackend({ 'GET /api/v1/health': { status: 'ok' }, 'GET /api/v1/projects': [] })
    render(<App />)
    expect(await screen.findByText(/Create a project and a datapoint in the side bar/)).toBeInTheDocument()
  })
})
