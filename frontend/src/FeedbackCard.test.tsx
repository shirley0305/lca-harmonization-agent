import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import FeedbackCard from './FeedbackCard'
import type { AskFeedback, AskFeedbackList } from './api'
import { fakeBackend } from './testUtils'

// AI evaluation 页的 👍 / 👎 卡片：待审核的进测试集（填工具和数字）或忽略。数据是虚构的。

const item = (id: number, rating: 'up' | 'down', extra: Partial<AskFeedback> = {}): AskFeedback => ({
  id,
  datapoint_id: 3,
  study: 'Demo Co / Contract 1',
  question: rating === 'up' ? 'Which activity contributes most?' : 'How much would 20% less electricity save?',
  answer: rating === 'up' ? 'Electricity for the workstations.' : 'About 135 t CO2e.',
  tools: rating === 'up' ? ['top_activities', 'top_activities'] : [],
  activity_ids: [],
  rating,
  reason: rating === 'down' ? 'wrong_number' : null,
  comment: rating === 'down' ? 'should use what_if' : null,
  status: 'new',
  expected_tools: null,
  expected_numbers: null,
  created_by: 'researcher',
  created_at: new Date().toISOString(),
  reviewed_by: null,
  reviewed_at: null,
  ...extra,
})
const LIST: AskFeedbackList = {
  counts: { new: 2, added: 1, dismissed: 0, up: 2, down: 1 },
  tools: ['hotspots', 'top_activities', 'what_if'],
  items: [item(2, 'down'), item(1, 'up')],
}

afterEach(() => vi.unstubAllGlobals())

describe('FeedbackCard', () => {
  it('lists rated answers to review with their reason and note', async () => {
    fakeBackend({ 'GET /api/v1/ask-feedback?status=new': LIST })
    render(<FeedbackCard />)
    expect(await screen.findByText('How much would 20% less electricity save?')).toBeInTheDocument()
    expect(screen.getByText('3 rated · 2 helpful · 1 not helpful · 1 in the test set')).toBeInTheDocument()
    expect(screen.getByText('Wrong number')).toBeInTheDocument()
    expect(screen.getByText('Note: should use what_if')).toBeInTheDocument()
    expect(screen.getByText(/“Electricity for the workstations.” · top_activities$/)).toBeInTheDocument()
    expect(screen.getAllByText('Demo Co / Contract 1')).toHaveLength(2)
    expect(screen.getAllByText('today')).toHaveLength(2)
  })

  it('shows the whole of a long answer on request', async () => {
    const long = 'A'.repeat(120) + ' and then the rest of a long answer.'
    fakeBackend({ 'GET /api/v1/ask-feedback?status=new': { ...LIST, items: [item(1, 'up', { answer: long })] } })
    render(<FeedbackCard />)
    fireEvent.click(await screen.findByRole('button', { name: 'Show all' }))
    expect(screen.getByText(/the rest of a long answer/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Show less' }))
    expect(screen.queryByText(/the rest of a long answer/)).not.toBeInTheDocument()
  })

  it('adds a helpful answer with its own tools, and a number, to the test set', async () => {
    const calls = fakeBackend({
      'GET /api/v1/ask-feedback?status=new': LIST,
      'POST /api/v1/ask-feedback/1/add': item(1, 'up', { status: 'added' }),
    })
    render(<FeedbackCard />)
    await screen.findByText('Which activity contributes most?')
    fireEvent.click(screen.getAllByRole('button', { name: 'Add to test set' })[1])
    const dialog = await screen.findByRole('dialog')
    fireEvent.change(within(dialog).getByLabelText('Numbers the answer must contain'), { target: { value: '178.8, 27.6' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add to test set' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    expect(calls.find((c) => c.method === 'POST')!.body).toEqual({
      question: 'Which activity contributes most?',
      expected_tools: ['top_activities'],
      expected_numbers: [178.8, 27.6],
    })
  })

  it('dismisses one and shows the empty state before anything is rated', async () => {
    const calls = fakeBackend({
      'GET /api/v1/ask-feedback?status=new': LIST,
      'POST /api/v1/ask-feedback/2/dismiss': item(2, 'down', { status: 'dismissed' }),
    })
    render(<FeedbackCard />)
    await screen.findByText('How much would 20% less electricity save?')
    fireEvent.click(screen.getAllByRole('button', { name: 'Dismiss' })[0])
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/2/dismiss'))).toBe(true))
  })

  it('says how to rate when nothing is rated yet', async () => {
    fakeBackend({ 'GET /api/v1/ask-feedback?status=new': { ...LIST, counts: { new: 0, added: 0, dismissed: 0, up: 0, down: 0 }, items: [] } })
    render(<FeedbackCard />)
    expect(await screen.findByText(/No answers rated yet/)).toBeInTheDocument()
  })
})
