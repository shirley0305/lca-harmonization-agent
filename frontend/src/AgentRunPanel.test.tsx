import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import AgentRunPanel from './AgentRunPanel'
import { fakeBackend } from './testUtils'

const RUN = {
  id: 5, datapoint_id: 3, kind: 'classify', status: 'queued', model: null, total: 0,
  processed: 0, tokens: 0, error: null, started_at: '2026-10-18T09:00:00Z', finished_at: null,
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('AgentRunPanel', () => {
  it('starts a run, shows progress and reports when it is done', async () => {
    // 轮询先一直返回“运行中 30/60”；测试看到进度之后把 done 设为 true，再返回“成功”
    let done = false
    const running = { ...RUN, status: 'running', total: 60, processed: 30, model: 'deepseek-flash' }
    const succeeded = { ...running, status: 'succeeded', processed: 60, tokens: 9000 }
    const calls = fakeBackend({
      'GET /api/v1/datapoints/3/runs/latest?kind=classify': null,
      'POST /api/v1/datapoints/3/runs': () => ({ status: 202, body: RUN }),
      'GET /api/v1/runs/5': () => ({ status: 200, body: done ? succeeded : running }),
    })
    const onFinished = vi.fn()
    render(<AgentRunPanel kind="classify" datapointId={3} onFinished={onFinished} pollMs={10} />)

    fireEvent.click(await screen.findByRole('button', { name: 'Classify activities' }))
    expect(await screen.findByText('Classifying… 30 / 60')).toBeInTheDocument()
    expect(onFinished).not.toHaveBeenCalled()
    done = true
    expect(await screen.findByText('Classified with deepseek-flash (9000 tokens).')).toBeInTheDocument()
    expect(onFinished).toHaveBeenCalledOnce()
    const post = calls.find((c) => c.method === 'POST')
    expect(post?.body).toEqual({ kind: 'classify', scope: 'all' })
    // 结束后不再轮询
    const polls = calls.filter((c) => c.url === '/api/v1/runs/5').length
    await new Promise((r) => setTimeout(r, 50))
    expect(calls.filter((c) => c.url === '/api/v1/runs/5').length).toBe(polls)
  })

  it('keeps showing the progress of a run that was already going', async () => {
    fakeBackend({
      'GET /api/v1/datapoints/3/runs/latest?kind=classify': { ...RUN, status: 'running', total: 10, processed: 4 },
      'GET /api/v1/runs/5': { ...RUN, status: 'running', total: 10, processed: 4 },
    })
    render(<AgentRunPanel kind="classify" datapointId={3} onFinished={() => {}} pollMs={10} />)
    expect(await screen.findByText('Classifying… 4 / 10')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Classify again/ })).toBeDisabled()
  })

  it('shows why a run failed', async () => {
    fakeBackend({
      'GET /api/v1/datapoints/3/runs/latest?kind=classify': { ...RUN, status: 'failed', error: 'RuntimeError: boom' },
    })
    render(<AgentRunPanel kind="classify" datapointId={3} onFinished={() => {}} />)
    expect(await screen.findByText('The classification failed.')).toBeInTheDocument()
    expect(screen.getByText('RuntimeError: boom')).toBeInTheDocument()
  })

  it('shows the backend message when the agent cannot start', async () => {
    fakeBackend({
      'GET /api/v1/datapoints/3/runs/latest?kind=classify': null,
      'POST /api/v1/datapoints/3/runs': () => ({
        status: 503,
        body: { code: 'llm_not_configured', message: 'LLM is not configured: set LLM_API_KEY in .env.' },
      }),
    })
    render(<AgentRunPanel kind="classify" datapointId={3} onFinished={() => {}} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Classify activities' }))
    expect(await screen.findByText(/set LLM_API_KEY/)).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Classify activities' })).toBeEnabled())
  })

  it('runs the factor matching with its own labels', async () => {
    const calls = fakeBackend({
      'GET /api/v1/datapoints/3/runs/latest?kind=match': null,
      'POST /api/v1/datapoints/3/runs': () => ({ status: 202, body: { ...RUN, kind: 'match' } }),
      'GET /api/v1/runs/5': {
        ...RUN, kind: 'match', status: 'succeeded', model: 'deepseek-flash', total: 3, processed: 3, tokens: 700,
      },
    })
    const onFinished = vi.fn()
    render(<AgentRunPanel kind="match" datapointId={3} onFinished={onFinished} pollMs={10} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Match emission factors' }))
    expect(await screen.findByText('Matched with deepseek-flash (700 tokens).')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ kind: 'match', scope: 'all' })
    expect(onFinished).toHaveBeenCalledOnce()
  })

  it('offers to run only the activities still without a result', async () => {
    const done = { ...RUN, kind: 'match', status: 'succeeded', model: 'deepseek-flash', total: 20, processed: 20 }
    const calls = fakeBackend({
      'GET /api/v1/datapoints/3/runs/latest?kind=match': done,
      'POST /api/v1/datapoints/3/runs': () => ({ status: 202, body: { ...RUN, kind: 'match' } }),
      'GET /api/v1/runs/5': { ...done, id: 5, total: 3, processed: 3 },
    })
    const { rerender } = render(<AgentRunPanel kind="match" datapointId={3} onFinished={() => {}} missing={3} pollMs={10} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Match 3 without suggestions' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ kind: 'match', scope: 'missing' })
    // 全都有结果了：不再显示这个按钮
    rerender(<AgentRunPanel kind="match" datapointId={3} onFinished={() => {}} missing={0} pollMs={10} />)
    await waitFor(() => expect(screen.queryByRole('button', { name: /without suggestions/ })).not.toBeInTheDocument())
  })
})
