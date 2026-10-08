import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'

// 测试里没有真的后端：用 vi 把 fetch 换成一个假的，指定它返回什么
function mockFetch(response: Promise<Response>) {
  vi.stubGlobal('fetch', vi.fn(() => response))
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('App', () => {
  it('shows the three steps', () => {
    mockFetch(new Promise(() => {})) // 一直不返回 → 停在 "checking"
    render(<App />)
    expect(screen.getByText('Upload')).toBeInTheDocument()
    expect(screen.getByText('Review')).toBeInTheDocument()
    expect(screen.getByText('Results')).toBeInTheDocument()
  })

  it('shows "Backend connected" when the health check returns ok', async () => {
    mockFetch(Promise.resolve(new Response(JSON.stringify({ status: 'ok' }))))
    render(<App />)
    expect(await screen.findByText('Backend connected')).toBeInTheDocument()
  })

  it('shows an error when the backend is not reachable', async () => {
    mockFetch(Promise.reject(new Error('connection refused')))
    render(<App />)
    expect(await screen.findByText(/Backend not reachable/)).toBeInTheDocument()
  })
})
