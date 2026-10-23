import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ReviewPage from './ReviewPage'
import type { Activity, Factor, Mapping } from './api'
import { fakeBackend } from './testUtils'

const DP = { id: 3, project_id: 1, name: 'D1', goal_scope_complete: true }

const activity = (id: number, name: string, unit: string): Activity => ({
  id,
  source_file_id: 1,
  source_row: id,
  name,
  quantity: 2,
  unit,
  std_quantity: 2,
  std_unit: unit,
  flow_type: 'input',
  category: null,
  stage: 'Operations',
  stage_id: 1,
  process_id: 1,
})

const GRID: Factor = { id: 11, code: 'S0001', name: 'Grid electricity', unit: 'kWh', geography: 'SG', source: 'SEFR' }
const MARKET: Factor = { id: 12, code: 'E00001', name: 'market for electricity', unit: 'kWh', geography: 'SG', source: 'ecoinvent' }
const PAPER: Factor = { id: 13, code: 'E00009', name: 'paper production', unit: 'kg', geography: 'RoW', source: 'ecoinvent' }

const mapping = (id: number, activityId: number, chosen: Factor, confidence: number): Mapping => ({
  id,
  activity_id: activityId,
  status: 'suggested',
  no_suitable_factor: false,
  no_suggestion: false,
  changed_from_agent: false,
  reviewed_at: null,
  chosen,
  confidence,
  attention: confidence < 0.9 ? ['low_confidence'] : [],
  suggestions: [{ rank: 1, confidence, reason: `reason for ${chosen.name}`, factor: chosen }],
  unit: chosen.unit,
  conversion: null,
  converted_quantity: 2,
})

const ACTIVITIES = [activity(1, 'Electricity', 'kWh'), activity(2, 'Paper', 'kg')]
const MAPPINGS = [mapping(101, 1, GRID, 0.6), mapping(102, 2, PAPER, 0.95)]

function backend(extra: Record<string, unknown> = {}) {
  return fakeBackend({
    'GET /api/v1/datapoints/3/activities': ACTIVITIES,
    'GET /api/v1/datapoints/3/mappings?sort=attention': MAPPINGS,
    'GET /api/v1/datapoints/3/audit-log': [],
    ...extra,
  })
}

afterEach(() => {
  vi.unstubAllGlobals()
})

// 左栏里的一条（role=option，名字是活动名 + 状态行）
const item = (name: string) => screen.getByRole('option', { name: new RegExp(`^${name}`) })
// 右栏（选中那一条的审核内容）
const detail = () => screen.getByRole('region', { name: /^Review of / })

describe('ReviewPage', () => {
  it('lists the activities with their status and shows the first one in detail', async () => {
    backend()
    render(<ReviewPage datapoint={DP} />)
    // 需要注意的排在前面、默认选中；右栏写明原因和 Agent 选的因子
    expect(await screen.findByRole('region', { name: 'Review of Electricity' })).toBeInTheDocument()
    expect(item('Electricity')).toHaveAttribute('aria-selected', 'true')
    expect(within(item('Electricity')).getByText('Low confidence')).toBeInTheDocument()
    expect(within(item('Paper')).getByText('To review')).toBeInTheDocument()
    expect(within(detail()).getByText('Grid electricity')).toBeInTheDocument() // Agent 选的因子
    expect(within(detail()).getByText(/Confidence is below 90%/)).toBeInTheDocument()
    expect(within(detail()).getAllByText('reason for Grid electricity').length).toBeGreaterThan(0)
    expect(screen.getByText('0 of 2 reviewed')).toBeInTheDocument()

    // 点左栏另一条 → 右栏换成它
    fireEvent.click(item('Paper'))
    expect(screen.getByRole('region', { name: 'Review of Paper' })).toBeInTheDocument()

    fireEvent.click(screen.getByText('Attention 1'))
    expect(screen.queryByRole('option', { name: /^Paper/ })).not.toBeInTheDocument()
    // Paper 被筛掉了 → 右栏回到清单里第一条
    expect(screen.getByRole('region', { name: 'Review of Electricity' })).toBeInTheDocument()
  })

  it('accepts one activity, says it was saved and moves on to the next one to review', async () => {
    const calls = backend({
      'PATCH /api/v1/mappings/101': () => ({
        status: 200,
        body: { ...MAPPINGS[0], status: 'approved', attention: [], reviewed_at: '2026-10-18T12:00:00Z' },
      }),
    })
    render(<ReviewPage datapoint={DP} />)
    await screen.findByRole('region', { name: 'Review of Electricity' })
    fireEvent.click(within(detail()).getByRole('button', { name: 'Accept' }))
    expect(await screen.findByText('Saved: Electricity → Grid electricity')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ action: 'accept' })
    expect(within(item('Electricity')).getByText('Accepted')).toBeInTheDocument()
    expect(screen.getByText('1 of 2 reviewed')).toBeInTheDocument()
    // 自动跳到下一条待审的
    expect(screen.getByRole('region', { name: 'Review of Paper' })).toBeInTheDocument()
  })

  it('accepts every routine suggestion (confidence of 90% or more) in one go', async () => {
    const calls = backend({
      'POST /api/v1/datapoints/3/mappings/confirm': () => ({ status: 200, body: { confirmed: 1, skipped: [] } }),
    })
    render(<ReviewPage datapoint={DP} />)
    // 只有 Paper（95%）算常规；Electricity（60%）要单独看
    fireEvent.click(await screen.findByRole('button', { name: /Accept 1 high-confidence/ }))
    expect(await screen.findByText('Accept 1 suggestions?')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Accept all' }))
    expect(await screen.findByText('Accepted 1 suggestion')).toBeInTheDocument()
    const post = calls.find((c) => c.method === 'POST')
    expect(post?.body).toEqual({ mapping_ids: [102] })
  })

  it('switches to another of the agent\'s suggestions', async () => {
    const second = { rank: 2, confidence: 0.3, reason: 'Also electricity', factor: MARKET }
    const row = { ...MAPPINGS[0], suggestions: [...MAPPINGS[0].suggestions, second] }
    const calls = backend({
      'GET /api/v1/datapoints/3/mappings?sort=attention': [row, MAPPINGS[1]],
      'PATCH /api/v1/mappings/101': () => ({
        status: 200,
        body: { ...row, status: 'approved', chosen: MARKET, confidence: 0.3, attention: ['low_confidence'], changed_from_agent: true },
      }),
    })
    render(<ReviewPage datapoint={DP} />)
    // Agent 选的第 1 名在上面的框里；其他建议列在下面
    const others = await screen.findByRole('list', { name: 'Other suggestions' })
    const items = within(others).getAllByRole('listitem')
    expect(items).toHaveLength(1)
    fireEvent.click(within(items[0]).getByRole('button', { name: 'Use this' }))
    expect(await screen.findByText('Saved: Electricity → market for electricity')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ action: 'choose', factor_id: 12 })
    // 还有问题（置信度低）→ 留在这一条，不自动跳走
    expect(screen.getByRole('region', { name: 'Review of Electricity' })).toBeInTheDocument()
    expect(within(detail()).getByText('Changed')).toBeInTheDocument()
  })

  it('changes a factor through the library search', async () => {
    const calls = backend({
      'GET /api/v1/factors?q=market%20electricity': [MARKET],
      'PATCH /api/v1/mappings/101': () => ({
        status: 200,
        body: { ...MAPPINGS[0], status: 'approved', chosen: MARKET, confidence: null, attention: [], changed_from_agent: true },
      }),
    })
    render(<ReviewPage datapoint={DP} />)
    await screen.findByRole('region', { name: 'Review of Electricity' })
    fireEvent.click(within(detail()).getByRole('button', { name: 'Choose another' })) // 打开搜索
    const box = await screen.findByLabelText('Search the factor library')
    fireEvent.change(box, { target: { value: 'market electricity' } })
    fireEvent.keyDown(box, { key: 'Enter', code: 'Enter', keyCode: 13 })
    const results = await screen.findByRole('list', { name: 'Search results' })
    fireEvent.click(within(results).getByRole('button', { name: 'Use this' }))
    expect(await screen.findByText('Saved: Electricity → market for electricity')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ action: 'choose', factor_id: 12 })
    // 决定做完、没有遗留问题 → 跳到下一条；回去看 Electricity，标着 Changed
    fireEvent.click(item('Electricity'))
    await waitFor(() => expect(within(detail()).getByText('Changed')).toBeInTheDocument())
  })

  it('marks an activity as having no suitable factor', async () => {
    const calls = backend({
      'PATCH /api/v1/mappings/101': () => ({
        status: 200,
        body: { ...MAPPINGS[0], status: 'rejected', chosen: null, attention: [] },
      }),
    })
    render(<ReviewPage datapoint={DP} />)
    await screen.findByRole('region', { name: 'Review of Electricity' })
    fireEvent.click(within(detail()).getByRole('button', { name: 'No suitable factor' }))
    expect(await screen.findByText('Saved: Electricity → no suitable factor')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ action: 'no_suitable' })
    expect(within(item('Electricity')).getByText('No factor (confirmed)')).toBeInTheDocument()
  })

  it('adds a unit conversion with its source when the factor uses another kind of unit', async () => {
    const DIESEL: Factor = { id: 14, code: 'E00010', name: 'diesel, burned', unit: 'MJ', geography: 'GLO', source: 'ecoinvent' }
    const row: Mapping = {
      ...mapping(103, 3, DIESEL, 0.95),
      unit: 'l',
      converted_quantity: null,
      attention: ['unit_mismatch'],
    }
    const calls = fakeBackend({
      'GET /api/v1/datapoints/3/activities': [activity(3, 'Diesel', 'l')],
      'GET /api/v1/datapoints/3/mappings?sort=attention': [row],
      'GET /api/v1/datapoints/3/audit-log': [],
      'PUT /api/v1/mappings/103/conversion': () => ({
        status: 200,
        body: {
          ...row,
          attention: [],
          converted_quantity: 72,
          conversion: { from_unit: 'l', to_unit: 'MJ', factor: 36, source: 'Datasheet', automatic: false },
        },
      }),
    })
    render(<ReviewPage datapoint={DP} />)
    expect(await screen.findByText('l → MJ: add a conversion')).toBeInTheDocument()
    // 单位不同 → 不算常规，一键接受不包括它
    expect(screen.getByRole('button', { name: /Accept 0 high-confidence/ })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Add conversion' }))
    fireEvent.change(await screen.findByLabelText('Conversion factor'), { target: { value: '36' } })
    fireEvent.change(screen.getByLabelText('Source or assumption'), { target: { value: 'Datasheet' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Saved: 1 l = 36 MJ for Diesel')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({ factor: 36, source: 'Datasheet' })
    expect(screen.getByText('= 72 MJ')).toBeInTheDocument()
  })

  it('opens the activity chosen on the results page', async () => {
    backend()
    render(<ReviewPage datapoint={DP} focusActivityId={2} />)
    expect(await screen.findByRole('region', { name: 'Review of Paper' })).toBeInTheDocument()
    expect(item('Paper')).toHaveAttribute('aria-selected', 'true')
    expect(item('Electricity')).toHaveAttribute('aria-selected', 'false')
  })

  it('explains what to do when nothing has been matched yet', async () => {
    fakeBackend({
      'GET /api/v1/datapoints/3/activities': ACTIVITIES,
      'GET /api/v1/datapoints/3/mappings?sort=attention': [],
    })
    render(<ReviewPage datapoint={DP} />)
    expect(await screen.findByText(/No suggested factors yet/)).toBeInTheDocument()
  })
})
