import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ReportState } from './api'
import ReportDrawer from './ReportDrawer'
import { fakeBackend } from './testUtils'

afterEach(() => {
  vi.unstubAllGlobals()
})

const URL = '/api/v1/datapoints/4/report'
const SOURCES = [
  { name: 'overview', description: 'The study.' },
  { name: 'hotspots', description: 'Results by stage.' },
]
const base: ReportState = { status: 'none', planned_by: null, outline: [], sections: [], written: 0, error: null, sources: SOURCES }
const OUTLINE = [
  { title: 'Goal and scope', brief: 'Purpose.', sources: ['overview'] },
  { title: 'Results', brief: 'Totals.', sources: ['hotspots'] },
]

describe('ReportDrawer', () => {
  it('starts a draft, lets the researcher edit the outline and approves it', async () => {
    let state: ReportState = base
    const calls = fakeBackend({
      [`GET ${URL}`]: () => ({ status: 200, body: state }),
      [`POST ${URL}`]: () => {
        state = { ...base, status: 'review', planned_by: 'planner', outline: OUTLINE }
        return { status: 202, body: { ...base, status: 'planning' } }
      },
      [`PUT ${URL}/outline`]: () => {
        state = { ...state, status: 'writing' }
        return { status: 202, body: state }
      },
    })
    render(<ReportDrawer datapointId={4} open onClose={() => {}} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Start drafting' }))
    expect(await screen.findByText('Proposed outline · 2 sections')).toBeInTheDocument()

    // 改名、删掉第一节，再确认
    fireEvent.change(screen.getByLabelText('Section 2 title'), { target: { value: 'Main results' } })
    fireEvent.click(screen.getByRole('button', { name: 'Remove section 1' }))
    fireEvent.click(screen.getByRole('button', { name: 'Approve outline and write' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({
      sections: [{ title: 'Main results', brief: 'Totals.', sources: ['hotspots'] }],
    })
    expect(await screen.findByText('Writing the sections')).toBeInTheDocument()
  })

  it('shows the draft with checked and flagged numbers, and redrafts a section', async () => {
    const done: ReportState = {
      ...base,
      status: 'done',
      outline: OUTLINE,
      written: 2,
      sections: [
        { index: 0, title: 'Goal and scope', text: 'One contract is the functional unit.', flags: [], rewritten: false, error: null },
        { index: 1, title: 'Results', text: 'The total is 840.5 kg, and commuting adds 900.', flags: [900], rewritten: true, error: null },
      ],
    }
    const calls = fakeBackend({
      [`GET ${URL}`]: done,
      [`POST ${URL}/sections/1/redraft`]: { status: 202, body: { ...done, status: 'writing' } },
    })
    render(<ReportDrawer datapointId={4} open onClose={() => {}} />)
    const nav = await screen.findByRole('navigation', { name: 'Report sections' })
    fireEvent.click(within(nav).getByRole('button', { name: /Results/ }))
    expect(screen.getByText('840.5')).toHaveAttribute('title', 'Checked against the results')
    expect(screen.getByText('900').tagName).toBe('MARK')
    expect(screen.getByText(/Needs a look:/)).toBeInTheDocument()
    expect(screen.getByText(/Checked 1 of 2 numbers · the checker sent it back once/)).toBeInTheDocument()

    // 12/23：先弹小框，不写要求直接 Redraft = 和以前一样（不带请求体）
    fireEvent.click(screen.getByRole('button', { name: 'Redraft this section' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Redraft' }))
    await waitFor(() => expect(calls.some((c) => c.url === `${URL}/sections/1/redraft`)).toBe(true))
    expect(calls.find((c) => c.url === `${URL}/sections/1/redraft`)?.body).toBeUndefined()
  })

  it('offers to continue a draft that stopped halfway', async () => {
    const calls = fakeBackend({
      [`GET ${URL}`]: { ...base, status: 'stopped', outline: OUTLINE, error: 'server stopped' },
      [`POST ${URL}/continue`]: { status: 202, body: { ...base, status: 'writing', outline: OUTLINE } },
    })
    render(<ReportDrawer datapointId={4} open onClose={() => {}} />)
    expect(await screen.findByText(/The agents stopped: server stopped/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    await waitFor(() => expect(calls.some((c) => c.url === `${URL}/continue`)).toBe(true))
  })

  it('opens on the summary with the editor notes, and the notes lead to their sections', async () => {
    // 12/21 editor：写完先看执行摘要；提示只给研究员看，点节名跳过去；摘要不能单独重写
    const done: ReportState = {
      ...base,
      status: 'done',
      outline: OUTLINE,
      written: 2,
      sections: [
        { index: 0, title: 'Goal and scope', text: 'One contract is the functional unit.', flags: [], rewritten: false, error: null },
        { index: 1, title: 'Results', text: 'The total is 840.5 kg.', flags: [], rewritten: false, error: null },
      ],
      summary: {
        text: 'One contract emits 840.5 kg, about 912.4 with commuting.',
        flags: [912.4],
        rewritten: true,
        notes: [{ sections: ['Goal and scope', 'Results'], note: 'Both explain the functional unit.' }],
        error: null,
      },
    }
    fakeBackend({ [`GET ${URL}`]: done })
    render(<ReportDrawer datapointId={4} open onClose={() => {}} />)
    expect(await screen.findByRole('heading', { name: 'Executive summary' })).toBeInTheDocument()
    expect(screen.getByText('840.5')).toHaveAttribute('title', 'Checked against the sections')
    expect(screen.getByText('912.4').tagName).toBe('MARK')
    expect(screen.getByText(/Checked 1 of 2 numbers against the sections/)).toBeInTheDocument()
    expect(screen.getByText('For you only: not in the Word file.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Redraft this section' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '2 Results' }))
    expect(await screen.findByRole('heading', { name: '2 Results' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Redraft this section' })).toBeInTheDocument()
  })

  it('shows the editor as the last step while the sections are written', async () => {
    fakeBackend({
      [`GET ${URL}`]: { ...base, status: 'writing', outline: OUTLINE, written: 1, sections: [] },
    })
    render(<ReportDrawer datapointId={4} open onClose={() => {}} />)
    expect(await screen.findByText('· the editor reads all sections')).toBeInTheDocument()
    expect(screen.getByText('Waiting')).toBeInTheDocument()
  })

  it('redrafts a section with a request and shows a section table with checked numbers', async () => {
    // 12/23：重写时写一句要求（可点常用的）；一节可以带一张小表，表里的数和正文一样标
    const done: ReportState = {
      ...base,
      status: 'done',
      outline: OUTLINE,
      written: 2,
      sections: [
        { index: 0, title: 'Goal and scope', text: 'One contract.', flags: [], rewritten: false, error: null },
        {
          index: 1,
          title: 'Results',
          text: 'Commuting matters most.',
          flags: [9999.9],
          rewritten: true,
          error: null,
          table: { title: 'Alternatives', columns: ['Factor', 'Total'], rows: [['Car', '1,338'], ['Bus', '9999.9']] },
        },
      ],
    }
    const calls = fakeBackend({
      [`GET ${URL}`]: done,
      [`POST ${URL}/sections/1/redraft`]: { status: 202, body: { ...done, status: 'writing' } },
    })
    render(<ReportDrawer datapointId={4} open onClose={() => {}} />)
    const nav = await screen.findByRole('navigation', { name: 'Report sections' })
    fireEvent.click(within(nav).getByRole('button', { name: /Results/ }))
    expect(screen.getByText('Table 2.1 · Alternatives · numbers checked like the text')).toBeInTheDocument()
    expect(screen.getByText('1,338')).toHaveAttribute('title', 'Checked against the results')
    expect(screen.getByText('9999.9').tagName).toBe('MARK')
    expect(screen.getByText(/Checked 1 of 2 numbers/)).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Redraft this section' }))
    fireEvent.change(await screen.findByLabelText('What to change'), { target: { value: 'Lead with commuting' } })
    fireEvent.click(screen.getByRole('button', { name: 'Shorter' }))
    fireEvent.click(screen.getByRole('button', { name: 'Redraft' }))
    await waitFor(() => expect(calls.some((c) => c.url === `${URL}/sections/1/redraft`)).toBe(true))
    expect(calls.find((c) => c.url === `${URL}/sections/1/redraft`)?.body).toEqual({ instruction: 'Lead with commuting, shorter' })
  })
})
