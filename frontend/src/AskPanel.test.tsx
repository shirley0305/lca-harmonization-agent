import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import AskPanel from './AskPanel'
import type { AskAnswer } from './api'
import { fakeBackend, sse } from './testUtils'

const DP = { id: 3, project_id: 1, name: 'Contract T1', goal_scope_complete: true }
const URL = 'POST /api/v1/datapoints/3/ask/stream'
// 流式回答：先报查了哪个工具，回答分两段到达，最后是完整结果
const stream = (a: AskAnswer) => () =>
  sse([
    ['step', { tool: 'data_issues', args: {} }],
    ['text', { text: a.answer.slice(0, 10) }],
    ['text', { text: a.answer.slice(10) }],
    ['done', a],
  ])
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

// 12/25 面板一打开会先取保存的对话（GET）；只看提问的请求
const asks = (calls: { method: string; url: string; body: unknown }[]) => calls.filter((c) => c.url.endsWith('/ask/stream'))
const LIST = 'GET /api/v1/datapoints/3/ask/conversations'

describe('AskPanel', () => {
  it('asks with the page it is on and shows the answer, its sources and the look-ups', async () => {
    const calls = fakeBackend({ [URL]: stream(ANSWER) })
    render(<AskPanel datapoint={DP} page="inventory" />)
    fireEvent.click(screen.getByRole('button', { name: 'Which data problems are open?' }))
    expect(await screen.findByText(ANSWER.answer)).toBeInTheDocument()
    expect(asks(calls)[0].body).toEqual({ question: 'Which data problems are open?', page: 'inventory', history: [] })
    expect(screen.getByText('Waste (laptop)')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /How this was found · 2 look-ups/ }))
    expect(screen.getByText('Open data problems')).toBeInTheDocument()
    expect(screen.getByText(/not available: No results yet/)).toBeInTheDocument()
  })

  it('suggests different questions on each page and sends typed questions', async () => {
    const calls = fakeBackend({ [URL]: stream({ ...ANSWER, question: 'What is the total?' }) })
    const { rerender } = render(<AskPanel datapoint={DP} page="results" />)
    expect(screen.getByRole('button', { name: 'What are the main hotspots?' })).toBeInTheDocument()
    rerender(<AskPanel datapoint={DP} page="review" />)
    expect(screen.getByRole('button', { name: 'Which factors still need review?' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Question'), { target: { value: 'What is the total?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
    await waitFor(() => expect(asks(calls)).toHaveLength(1))
    expect(asks(calls)[0].body).toEqual({ question: 'What is the total?', page: 'review', history: [] })
  })

  it('saves a helpful rating at once and asks what was wrong before saving a bad one', async () => {
    const calls = fakeBackend({
      [URL]: stream(ANSWER),
      'POST /api/v1/datapoints/3/ask/feedback': { id: 1 },
    })
    render(<AskPanel datapoint={DP} page="inventory" />)
    fireEvent.click(screen.getByRole('button', { name: 'Which data problems are open?' }))
    await screen.findByText(ANSWER.answer)
    fireEvent.click(screen.getByRole('button', { name: 'Not helpful' }))
    expect(screen.getByText('What was wrong?')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Wrong activity' }))
    fireEvent.change(screen.getByLabelText('What the right answer should say'), { target: { value: 'Should list the duplicate too' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(await screen.findByText('Thanks — saved for review')).toBeInTheDocument()
    const sent = calls.find((c) => c.url.endsWith('/ask/feedback'))!
    expect(sent.body).toEqual({
      question: 'Which data problems are open?',
      answer: ANSWER.answer,
      tools: ['data_issues', 'hotspots'],
      activity_ids: [9],
      rating: 'down',
      reason: 'wrong_activity',
      comment: 'Should list the duplicate too',
    })
    fireEvent.click(screen.getByRole('button', { name: 'Helpful' })) // 已经评过：不再存
    expect(calls.filter((c) => c.url.endsWith('/ask/feedback'))).toHaveLength(1)
  })

  it('shows the error when the language model is not reachable', async () => {
    fakeBackend({ [URL]: () => ({ status: 503, body: { code: 'llm_unavailable', message: 'The language model could not answer.' } }) })
    render(<AskPanel datapoint={DP} page="overview" />)
    fireEvent.click(screen.getByRole('button', { name: 'What does this study cover?' }))
    expect(await screen.findByText('The language model could not answer.')).toBeInTheDocument()
  })

  it('shows what it is looking up while waiting, then the text as it arrives', async () => {
    let finish: (r: Response) => void = () => {}
    const encoder = new TextEncoder()
    let push: (text: string) => void = () => {}
    let close: () => void = () => {}
    const body = new ReadableStream<Uint8Array>({
      start(c) {
        push = (t) => c.enqueue(encoder.encode(t))
        close = () => c.close()
      },
    })
    vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>((resolve) => (finish = resolve))))
    render(<AskPanel datapoint={DP} page="inventory" />)
    fireEvent.click(screen.getByRole('button', { name: 'Which data problems are open?' }))
    finish(new Response(body, { headers: { 'Content-Type': 'text/event-stream' } }))
    push('event: step\ndata: {"tool": "data_issues", "args": {}}\n\n')
    expect(await screen.findByText('Open data problems…')).toBeInTheDocument()
    push('event: text\ndata: {"text": "Waste (laptop) has"}\n\nevent: te') // 半条消息：等下一段
    expect(await screen.findByText('Waste (laptop) has')).toBeInTheDocument()
    push(`xt\ndata: {"text": " its sign reversed in the file (row 5)."}\n\nevent: done\ndata: ${JSON.stringify(ANSWER)}\n\n`)
    close()
    expect(await screen.findByText(ANSWER.answer)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /How this was found/ })).toBeInTheDocument()
  })

  it('sends the earlier answers with a follow-up question when nothing is saved, and New chat clears them', async () => {
    const calls = fakeBackend({ [URL]: stream(ANSWER) })
    render(<AskPanel datapoint={DP} page="inventory" />)
    fireEvent.click(screen.getByRole('button', { name: 'Which data problems are open?' }))
    await screen.findByText(ANSWER.answer)
    fireEvent.change(screen.getByLabelText('Question'), { target: { value: 'Why?' } })
    // 等回答时按钮转圈，转圈图标淡出的动画还在时名字是 “loading Ask”
    fireEvent.click(screen.getByRole('button', { name: /Ask$/ }))
    await waitFor(() => expect(asks(calls)).toHaveLength(2))
    expect(asks(calls)[1].body).toEqual({
      question: 'Why?',
      page: 'inventory',
      history: [{ question: 'Which data problems are open?', answer: ANSWER.answer }],
    })
    await waitFor(() => expect(screen.getAllByText(ANSWER.answer)).toHaveLength(2))
    fireEvent.click(screen.getByRole('button', { name: 'New chat' }))
    expect(screen.queryByText(ANSWER.answer)).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Which data problems are open?' }))
    await waitFor(() => expect(asks(calls)).toHaveLength(3))
    expect((asks(calls)[2].body as { history: unknown[] }).history).toEqual([])
  })

  it('shows an error that arrives in the stream', async () => {
    fakeBackend({ [URL]: () => sse([['error', { code: 'llm_unavailable', message: 'The model timed out.' }]]) })
    render(<AskPanel datapoint={DP} page="overview" />)
    fireEvent.click(screen.getByRole('button', { name: 'What does this study cover?' }))
    expect(await screen.findByText('The model timed out.')).toBeInTheDocument()
  })

  it('asks to choose a study first', () => {
    render(<AskPanel datapoint={null} page="overview" />)
    expect(screen.getByText(/Choose a study/)).toBeInTheDocument()
  })
})

describe('AskPanel chart', () => {
  it('draws the chart that came with the answer', async () => {
    fakeBackend({
      [URL]: stream({
        ...ANSWER,
        chart: {
          title: 'Change in the total of gwp100 if one factor is swapped',
          kind: 'change',
          rows: [
            { label: 'Total waste generated → market for municipal solid waste', activity_id: 9, value: 0.082, text: '+8.2%' },
            { label: 'Bus → electric bus', activity_id: 10, value: -0.002, text: '-0.2%' },
          ],
        },
      }),
    })
    render(<AskPanel datapoint={DP} page="results" />)
    fireEvent.click(screen.getByRole('button', { name: 'How reliable is the total?' })) // 假后端：回答和问题无关，只看图
    const chart = await screen.findByRole('figure', { name: /if one factor is swapped/ })
    expect(chart).toHaveTextContent('+8.2%')
    expect(chart).toHaveTextContent('-0.2%')
  })

  it('shows no chart when the answer has none', async () => {
    fakeBackend({ [URL]: stream({ ...ANSWER, chart: null }) })
    render(<AskPanel datapoint={DP} page="inventory" />)
    fireEvent.click(screen.getByRole('button', { name: 'Which data problems are open?' }))
    await screen.findByText(ANSWER.answer)
    expect(screen.queryByRole('figure')).not.toBeInTheDocument()
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
  })

  it('lists the method note sections the answer is based on', async () => {
    const label = 'Data quality and uncertainty › Uncertainty range'
    fakeBackend({ [URL]: stream({ ...ANSWER, sources: [{ label, path: 'docs/methodology/07-data-quality-and-uncertainty.md' }] }) })
    render(<AskPanel datapoint={DP} page="inventory" />)
    fireEvent.click(screen.getByRole('button', { name: 'Which data problems are open?' }))
    await screen.findByText(ANSWER.answer)
    expect(screen.getByText('From the method notes')).toBeInTheDocument()
    expect(screen.getByText(label)).toBeInTheDocument()
  })

  it('warns about numbers that could not be traced to the study data', async () => {
    fakeBackend({ [URL]: stream({ ...ANSWER, unverified_numbers: [41700] }) })
    render(<AskPanel datapoint={DP} page="inventory" />)
    fireEvent.click(screen.getByRole('button', { name: 'Which data problems are open?' }))
    await screen.findByText(ANSWER.answer)
    expect(screen.getByRole('note')).toHaveTextContent('Could not trace this number to the study data: 41,700. Check before using.')
  })

  it('reopens the last saved conversation and asks the next question in it', async () => {
    const saved = { ...ANSWER, conversation_id: 7, summarized_turns: 2 }
    const calls = fakeBackend({
      [LIST]: [{ id: 7, datapoint_id: 3, title: 'Which data problems are open?', turns: 6, summarized_turns: 2, updated_at: null }],
      'GET /api/v1/ask/conversations/7': {
        id: 7, datapoint_id: 3, title: 'Which data problems are open?', turns: 6, summarized_turns: 2, updated_at: null,
        items: [{ question: 'Which data problems are open?', answer: saved }],
      },
      [URL]: stream(saved),
    })
    render(<AskPanel datapoint={DP} page="inventory" />)
    expect(await screen.findByText(ANSWER.answer)).toBeInTheDocument()
    expect(screen.getByText(/Earlier questions in this chat are summarised/)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Question'), { target: { value: 'Why?' } })
    fireEvent.click(screen.getByRole('button', { name: /Ask$/ }))
    await waitFor(() => expect(asks(calls)).toHaveLength(1))
    expect(asks(calls)[0].body).toEqual({ question: 'Why?', page: 'inventory', conversation_id: 7 })
  })

  it('lists saved conversations under History, opens one and deletes one', async () => {
    const row = (id: number, title: string, turns: number) => ({ id, datapoint_id: 3, title, turns, summarized_turns: 0, updated_at: null })
    const calls = fakeBackend({
      [LIST]: [row(8, 'What is the total?', 1), row(5, 'Which data problems are open?', 3)],
      'GET /api/v1/ask/conversations/8': { ...row(8, 'What is the total?', 1), items: [{ question: 'What is the total?', answer: { ...ANSWER, answer: 'The total is in the results.' } }] },
      'GET /api/v1/ask/conversations/5': { ...row(5, 'Which data problems are open?', 3), items: [{ question: 'Which data problems are open?', answer: ANSWER }] },
      'DELETE /api/v1/ask/conversations/8': () => new Response(null, { status: 204 }),
    })
    render(<AskPanel datapoint={DP} page="inventory" />)
    expect(await screen.findByText('The total is in the results.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'History' }))
    expect(await screen.findByText('3 questions')).toBeInTheDocument()
    expect(screen.getByText('1 question · current')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Delete “What is the total?”' }))
    // 先确认：只点删除按钮不删
    expect(await screen.findByText('Delete this conversation?')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(screen.queryByText('1 question · current')).not.toBeInTheDocument())
    expect(calls.some((c) => c.method === 'DELETE')).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: /^Which data problems are open\?/ }))
    expect(await screen.findByText(ANSWER.answer)).toBeInTheDocument()
    expect(screen.queryByText('The total is in the results.')).not.toBeInTheDocument()
  })
})
