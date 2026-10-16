import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { fakeBackend } from './testUtils'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('App', () => {
  it('shows the four steps', () => {
    fakeBackend({ 'GET /api/v1/health': { status: 'ok' }, 'GET /api/v1/projects': [] })
    render(<App />)
    for (const step of ['Goal & Scope', 'Upload', 'Review', 'Results']) {
      expect(screen.getByText(step)).toBeInTheDocument()
    }
  })

  it('shows "Backend connected" when the health check returns ok', async () => {
    fakeBackend({ 'GET /api/v1/health': { status: 'ok' }, 'GET /api/v1/projects': [] })
    render(<App />)
    expect(await screen.findByText('Backend connected')).toBeInTheDocument()
  })

  it('shows an error when the backend is not reachable', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('connection refused'))))
    render(<App />)
    expect(await screen.findByText(/Backend not reachable —/)).toBeInTheDocument()
  })

  it('asks for a datapoint before showing the goal and scope form', async () => {
    fakeBackend({ 'GET /api/v1/health': { status: 'ok' }, 'GET /api/v1/projects': [] })
    render(<App />)
    expect(await screen.findByText(/Create a project and a datapoint/)).toBeInTheDocument()
  })
})
