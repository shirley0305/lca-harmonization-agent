import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import AskPanel from './AskPanel'
import ProposalCard from './ProposalCard'
import type { AskAnswer, AskProposal } from './api'
import { fakeBackend, sse } from './testUtils'

const DP = { id: 3, project_id: 1, name: 'Contract T1', goal_scope_complete: true }
const CONFIRM = 'POST /api/v1/datapoints/3/ask/actions/confirm'
const UNDO = 'POST /api/v1/datapoints/3/ask/actions/undo'
const in10min = () => new Date(Date.now() + 10 * 60000).toISOString()

const row = (i: number, name: string, confidence: number) => ({
  mapping_id: 100 + i,
  activity_id: i,
  activity: name,
  stage: 'Operations',
  factor: `Factor for ${name}`,
  unit: 'kWh',
  confidence,
})
const PROPOSAL = (): AskProposal => ({
  action: 'accept_suggestions',
  token: 'signed-token',
  count: 5,
  rows: [row(1, 'Grid electricity', 0.97), row(2, 'Bus commute', 0.95), row(3, 'General waste', 0.93), row(4, 'Paper', 0.92), row(5, 'Water', 0.91)],
  expires_at: in10min(),
})

afterEach(() => vi.unstubAllGlobals())

describe('ProposalCard', () => {
  it('lists the rows, changes nothing until Confirm, then offers Undo', async () => {
    const calls = fakeBackend({
      [CONFIRM]: { accepted: [101, 102, 103, 104], skipped: [{ mapping_id: 105, reason: 'changed since the proposal' }], undo_token: 'undo-token' },
      [UNDO]: { reopened: [101, 102, 103, 104], skipped: [] },
    })
    const changed = vi.fn()
    render(<ProposalCard datapointId={3} proposal={PROPOSAL()} onChanged={changed} />)
    expect(screen.getByText('Proposed: accept 5 suggestions')).toBeInTheDocument()
    expect(screen.getByText(/expires in (9|10) min/)).toBeInTheDocument()
    expect(screen.getByText('Grid electricity')).toBeInTheDocument()
    expect(screen.queryByText('Paper')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '+ 2 more' }))
    expect(screen.getByText('Paper')).toBeInTheDocument()
    expect(calls).toHaveLength(0) // 只看，不发请求

    fireEvent.click(screen.getByRole('button', { name: 'Confirm 5' }))
    expect(await screen.findByText(/Accepted 4/)).toBeInTheDocument()
    expect(screen.getByText(/skipped 1 \(changed since the proposal\)/)).toBeInTheDocument()
    expect(calls[0]).toMatchObject({ method: 'POST', url: CONFIRM.slice(5), body: { token: 'signed-token' } })
    expect(changed).toHaveBeenCalledTimes(1) // 12/19：确认后通知外面刷新审核页

    fireEvent.click(screen.getByRole('button', { name: 'Undo' }))
    expect(await screen.findByText(/Undone: 4 activities are waiting for review again/)).toBeInTheDocument()
    expect(calls[1].body).toEqual({ token: 'undo-token' })
    expect(changed).toHaveBeenCalledTimes(2)
  })

  it('cancel sends nothing', () => {
    const calls = fakeBackend({})
    render(<ProposalCard datapointId={3} proposal={PROPOSAL()} />)
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.getByText('Proposal cancelled. Nothing was changed.')).toBeInTheDocument()
    expect(calls).toHaveLength(0)
  })

  it('an expired proposal cannot be confirmed', () => {
    render(<ProposalCard datapointId={3} proposal={{ ...PROPOSAL(), expires_at: new Date(Date.now() - 1000).toISOString() }} />)
    expect(screen.getByText('expired')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Confirm/ })).not.toBeInTheDocument()
    expect(screen.getByText('Ask again to get a new proposal.')).toBeInTheDocument()
  })

  it('shows the server message when confirming fails', async () => {
    fakeBackend({ [CONFIRM]: () => ({ status: 410, body: { code: 'proposal_expired', message: 'This proposal has expired. Ask again to get a new one.' } }) })
    render(<ProposalCard datapointId={3} proposal={PROPOSAL()} />)
    fireEvent.click(screen.getByRole('button', { name: 'Confirm 5' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('This proposal has expired')
  })

  it('appears under the answer in the Ask panel', async () => {
    const answer: AskAnswer = {
      question: 'Accept the high-confidence matches',
      answer: '5 suggestions are proposed; check and confirm them below.',
      activities: [],
      steps: [{ tool: 'propose_accept_suggestions', args: {}, error: null }],
      tokens: 100,
      proposal: PROPOSAL(),
    }
    fakeBackend({ 'POST /api/v1/datapoints/3/ask/stream': () => sse([['done', answer]]) })
    render(<AskPanel datapoint={DP} page="review" />)
    fireEvent.click(screen.getByRole('button', { name: 'Accept the high-confidence matches' }))
    expect(await screen.findByRole('group', { name: 'Proposed action' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /How this was found · 1 look-up/ }))
    expect(screen.getByText('Suggestions that could be accepted (nothing changed)')).toBeInTheDocument()
  })
})
