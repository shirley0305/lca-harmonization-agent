import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import AskPanel from './AskPanel'
import type { AskAnswer } from './api'
import { fakeBackend } from './testUtils'

const DP = { id: 3, project_id: 1, name: 'Contract T1', goal_scope_complete: true }
const URL = 'POST /api/v1/datapoints/3/ask'
const ANSWER: AskAnswer = {
  question: 'Which data problems are open?',
  answer: 'Waste (laptop) has its sign reversed in the file (row 5).',
  activities: [{ activity_id: 9, name: 'Waste (laptop)', stage: 'Demobilisation' }],
  steps: [
    { tool: 'data_issues', args: {}, error: null },
    { tool: 'hotspots', args: {}, error: 'No results yet: no emission factor has been approved yet' },
  ],
  tokens: 300,
}

afterEach(() => vi.unstubAllGlobals())

describe('AskPanel', () => {
  it('asks with the page it is on and shows the answer, its sources and the look-ups', async () => {
    const calls = fakeBackend({ [URL]: ANSWER })
    render(<AskPanel datapoint={DP} page="inventory" />)
    fireEvent.click(screen.getByRole('button', { name: 'Which data problems are open?' }))
    expect(await screen.findByText(ANSWER.answer)).toBeInTheDocument()
    expect(calls[0].body).toEqual({ question: 'Which data problems are open?', page: 'inventory' })
    expect(screen.getByText('Waste (laptop)')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /How this was found · 2 look-ups/ }))
    expect(screen.getByText('Open data problems')).toBeInTheDocument()
    expect(screen.getByText(/not available: No results yet/)).toBeInTheDocument()
  })

  it('suggests different questions on each page and sends typed questions', async () => {
    const calls = fakeBackend({ [URL]: { ...ANSWER, question: 'What is the total?' } })
    const { rerender } = render(<AskPanel datapoint={DP} page="results" />)
    expect(screen.getByRole('button', { name: 'What are the main hotspots?' })).toBeInTheDocument()
    rerender(<AskPanel datapoint={DP} page="review" />)
    expect(screen.getByRole('button', { name: 'Which factors still need review?' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Question'), { target: { value: 'What is the total?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(calls[0].body).toEqual({ question: 'What is the total?', page: 'review' })
  })

  it('shows the error when the language model is not reachable', async () => {
    fakeBackend({ [URL]: () => ({ status: 503, body: { code: 'llm_unavailable', message: 'The language model could not answer.' } }) })
    render(<AskPanel datapoint={DP} page="overview" />)
    fireEvent.click(screen.getByRole('button', { name: 'What does this study cover?' }))
    expect(await screen.findByText('The language model could not answer.')).toBeInTheDocument()
  })

  it('asks to choose a study first', () => {
    render(<AskPanel datapoint={null} page="overview" />)
    expect(screen.getByText(/Choose a study/)).toBeInTheDocument()
  })
})

describe('AskPanel chart', () => {
  it('draws the chart that came with the answer', async () => {
    fakeBackend({
      [URL]: {
        ...ANSWER,
        chart: {
          title: 'Change in the total of gwp100 if one factor is swapped',
          kind: 'change',
          rows: [
            { label: 'Total waste generated → market for municipal solid waste', activity_id: 9, value: 0.082, text: '+8.2%' },
            { label: 'Bus → electric bus', activity_id: 10, value: -0.002, text: '-0.2%' },
          ],
        },
      },
    })
    render(<AskPanel datapoint={DP} page="results" />)
    fireEvent.click(screen.getByRole('button', { name: 'How reliable is the total?' })) // 假后端：回答和问题无关，只看图
    const chart = await screen.findByRole('figure', { name: /if one factor is swapped/ })
    expect(chart).toHaveTextContent('+8.2%')
    expect(chart).toHaveTextContent('-0.2%')
  })

  it('shows no chart when the answer has none', async () => {
    fakeBackend({ [URL]: { ...ANSWER, chart: null } })
    render(<AskPanel datapoint={DP} page="inventory" />)
    fireEvent.click(screen.getByRole('button', { name: 'Which data problems are open?' }))
    await screen.findByText(ANSWER.answer)
    expect(screen.queryByRole('figure')).not.toBeInTheDocument()
  })
})
