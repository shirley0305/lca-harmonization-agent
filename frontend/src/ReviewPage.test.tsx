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

// 表格里的一行（按活动名找）
const row = (name: string) => screen.getByText(name).closest('tr') as HTMLElement
// 展开那一行的选项（Agent 的建议、搜索）
const openOptions = (name: string) => fireEvent.click(screen.getByRole('button', { name: `Options for ${name}` }))

describe('ReviewPage', () => {
  it('lists every activity with the agent\'s first choice, its confidence and status', async () => {
    backend()
    render(<ReviewPage datapoint={DP} />)
    expect(await screen.findByText('Grid electricity')).toBeInTheDocument()
    // 12/21 状态列写档位：60% → 仔细审，95% → 快速确认
    expect(within(row('Electricity')).getByText('Careful review')).toBeInTheDocument()
    expect(within(row('Electricity')).getByText('60%')).toBeInTheDocument()
    expect(within(row('Paper')).getByText('Quick confirm')).toBeInTheDocument()
    expect(screen.getByText('0 of 2 reviewed')).toBeInTheDocument()
    // 筛选：只看要仔细审的
    fireEvent.click(screen.getByText('Careful'))
    expect(screen.queryByText('Paper')).not.toBeInTheDocument()
  })

  it('reads the table again when a proposal was confirmed in Ask (12/19)', async () => {
    const calls = backend()
    const { rerender } = render(<ReviewPage datapoint={DP} reloadKey={0} />)
    await screen.findByText('Grid electricity')
    const reads = () => calls.filter((c) => c.url.includes('/mappings?')).length
    expect(reads()).toBe(1)
    rerender(<ReviewPage datapoint={DP} reloadKey={1} />)
    await waitFor(() => expect(reads()).toBe(2))
  })

  it('accepts the first choice of the selected rows in one go', async () => {
    const calls = backend({
      'POST /api/v1/datapoints/3/mappings/confirm': () => ({ status: 200, body: { confirmed: 2, skipped: [] } }),
    })
    render(<ReviewPage datapoint={DP} />)
    await screen.findByText('Grid electricity')
    fireEvent.click(screen.getByLabelText('Select Electricity'))
    fireEvent.click(screen.getByLabelText('Select Paper'))
    expect(screen.getByText('2 selected')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Accept suggested factor/ }))
    expect(await screen.findByText('Accepted 2 suggestions')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ mapping_ids: [101, 102] })
  })

  it('selects every routine suggestion (confidence of 90% or more) with one button', async () => {
    const calls = backend({
      'POST /api/v1/datapoints/3/mappings/confirm': () => ({ status: 200, body: { confirmed: 1, skipped: [] } }),
    })
    render(<ReviewPage datapoint={DP} />)
    // 只有 Paper（95%）算常规；Electricity（60%）要单独看
    fireEvent.click(await screen.findByRole('button', { name: 'Select these 1' }))
    expect(screen.getByText('1 selected')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Accept suggested factor/ }))
    expect(await screen.findByText('Accepted 1 suggestion')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ mapping_ids: [102] })
  })

  it('marks the selected rows as having no suitable factor', async () => {
    const calls = backend({
      'PATCH /api/v1/mappings/101': () => ({ status: 200, body: { ...MAPPINGS[0], status: 'rejected', chosen: null, attention: [] } }),
    })
    render(<ReviewPage datapoint={DP} />)
    await screen.findByText('Grid electricity')
    fireEvent.click(screen.getByLabelText('Select Electricity'))
    fireEvent.click(screen.getByRole('button', { name: 'Mark no suitable factor' }))
    expect(await screen.findByText('Marked 1 as no suitable factor')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ action: 'no_suitable' })
  })

  it('accepts the first choice from the opened row', async () => {
    const calls = backend({
      'PATCH /api/v1/mappings/101': () => ({
        status: 200,
        body: { ...MAPPINGS[0], status: 'approved', attention: [], reviewed_at: '2026-10-18T12:00:00Z' },
      }),
    })
    render(<ReviewPage datapoint={DP} />)
    await screen.findByText('Grid electricity')
    openOptions('Electricity')
    const cards = await screen.findByRole('list', { name: 'Agent suggestions' })
    expect(within(cards).getByText('reason for Grid electricity')).toBeInTheDocument()
    // 12/21：60% 属于“仔细审”，提示说正确因子可能不在建议里
    expect(screen.getByText(/Confidence below 80%: the right factor may not be among the suggestions/)).toBeInTheDocument()
    fireEvent.click(within(cards).getByRole('button', { name: 'Accept' }))
    expect(await screen.findByText('Saved: Electricity → Grid electricity')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ action: 'accept' })
    expect(within(row('Electricity')).getByText('Accepted')).toBeInTheDocument()
    expect(screen.getByText('1 of 2 reviewed')).toBeInTheDocument()
  })

  it('switches to the agent\'s second suggestion', async () => {
    const second = { rank: 2, confidence: 0.3, reason: 'Also electricity', factor: MARKET }
    const r = { ...MAPPINGS[0], suggestions: [...MAPPINGS[0].suggestions, second] }
    const calls = backend({
      'GET /api/v1/datapoints/3/mappings?sort=attention': [r, MAPPINGS[1]],
      'PATCH /api/v1/mappings/101': () => ({
        status: 200,
        body: { ...r, status: 'approved', chosen: MARKET, confidence: 0.3, attention: ['low_confidence'], changed_from_agent: true },
      }),
    })
    render(<ReviewPage datapoint={DP} />)
    await screen.findByText('Grid electricity')
    openOptions('Electricity')
    const cards = await screen.findByRole('list', { name: 'Agent suggestions' })
    expect(within(cards).getAllByRole('listitem')).toHaveLength(2)
    fireEvent.click(within(screen.getByRole('listitem', { name: '#2 market for electricity' })).getByRole('button', { name: 'Use this' }))
    expect(await screen.findByText('Saved: Electricity → market for electricity')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ action: 'choose', factor_id: 12 })
    expect(within(row('Electricity')).getByText('Changed')).toBeInTheDocument()
  })

  it('enters a factor by hand when nothing in the library fits (FR-10)', async () => {
    const MANUAL: Factor = { id: 50, code: 'M0001', name: 'Supplier PCF: grid', unit: 'kWh', geography: 'SG', source: 'Researcher-entered' }
    const calls = backend({
      'PATCH /api/v1/mappings/101': () => ({
        status: 200,
        body: { ...MAPPINGS[0], status: 'approved', chosen: MANUAL, confidence: null, attention: [], changed_from_agent: true },
      }),
    })
    render(<ReviewPage datapoint={DP} />)
    await screen.findByText('Grid electricity')
    openOptions('Electricity')
    fireEvent.click(await screen.findByRole('button', { name: 'Enter a factor' }))
    // 抽屉：名字和单位先填好活动的
    const drawer = await screen.findByRole('dialog')
    expect(within(drawer).getByLabelText('Factor name')).toHaveValue('Electricity')
    expect(within(drawer).getByLabelText('Per unit')).toHaveValue('kWh')
    expect(within(drawer).getByText('kg CO2-eq per kWh')).toBeInTheDocument()
    // 没填值和来源：不保存
    fireEvent.click(within(drawer).getByRole('button', { name: 'Save and use' }))
    expect(await within(drawer).findByText('Say where the value comes from.')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'PATCH')).toBe(false)

    fireEvent.change(within(drawer).getByLabelText('Factor name'), { target: { value: 'Supplier PCF: grid' } })
    fireEvent.change(within(drawer).getByLabelText('GWP100'), { target: { value: '0.41' } })
    fireEvent.change(within(drawer).getByLabelText('Geography (optional)'), { target: { value: 'SG' } })
    fireEvent.change(within(drawer).getByLabelText('Source of the value'), { target: { value: 'Supplier report 2025' } })
    fireEvent.click(within(drawer).getByRole('button', { name: 'Save and use' }))
    expect(await screen.findByText('Saved: Electricity → Supplier PCF: grid (M0001)')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({
      action: 'manual',
      manual: { name: 'Supplier PCF: grid', unit: 'kWh', geography: 'SG', values: { gwp100: 0.41 }, reference: 'Supplier report 2025' },
    })
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(within(row('Electricity')).getByText('Changed')).toBeInTheDocument()
  })

  it('keeps the drawer open when saving a hand-entered factor fails', async () => {
    backend({
      'PATCH /api/v1/mappings/101': () => ({ status: 422, body: { code: 'unknown_category', message: 'Unknown impact category: gwp100.' } }),
    })
    render(<ReviewPage datapoint={DP} />)
    await screen.findByText('Grid electricity')
    openOptions('Electricity')
    fireEvent.click(await screen.findByRole('button', { name: 'Enter a factor' }))
    const drawer = await screen.findByRole('dialog')
    fireEvent.change(within(drawer).getByLabelText('GWP100'), { target: { value: '1' } })
    fireEvent.change(within(drawer).getByLabelText('Source of the value'), { target: { value: 'x' } })
    fireEvent.click(within(drawer).getByRole('button', { name: 'Save and use' }))
    expect(await screen.findByText('Unknown impact category: gwp100.')).toBeInTheDocument()
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    fireEvent.click(within(drawer).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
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
    await screen.findByText('Grid electricity')
    openOptions('Electricity')
    const box = await screen.findByLabelText('Search the factor library')
    fireEvent.change(box, { target: { value: 'market electricity' } })
    fireEvent.keyDown(box, { key: 'Enter', code: 'Enter', keyCode: 13 })
    // 结果出现在搜索框下面的下拉列表里；点一条 = 换上并接受，下拉关闭、搜索框清空
    fireEvent.click(await screen.findByText('market for electricity'))
    expect(await screen.findByText('Saved: Electricity → market for electricity')).toBeInTheDocument()
    expect(box).toHaveValue('')
    expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ action: 'choose', factor_id: 12 })
    await waitFor(() => expect(within(row('Electricity')).getByText('Changed')).toBeInTheDocument())
  })

  it('closes the search dropdown with the × in the search box', async () => {
    backend({ 'GET /api/v1/factors?q=market%20electricity': [MARKET] })
    render(<ReviewPage datapoint={DP} />)
    await screen.findByText('Grid electricity')
    openOptions('Electricity')
    const box = await screen.findByLabelText('Search the factor library')
    fireEvent.change(box, { target: { value: 'market electricity' } })
    fireEvent.keyDown(box, { key: 'Enter', code: 'Enter', keyCode: 13 })
    expect(await screen.findByText('market for electricity')).toBeInTheDocument()
    expect(box).toHaveAttribute('aria-expanded', 'true')
    fireEvent.click(document.querySelector('.ant-input-clear-icon')!)
    // 下拉关闭（antd 关闭后会留着隐藏的列表节点，所以看输入框的 aria-expanded）
    await waitFor(() => expect(box).toHaveAttribute('aria-expanded', 'false'))
    expect(box).toHaveValue('')
  })

  it('adds a unit conversion with its source when the factor uses another kind of unit', async () => {
    const DIESEL: Factor = { id: 14, code: 'E00010', name: 'diesel, burned', unit: 'MJ', geography: 'GLO', source: 'ecoinvent' }
    const r: Mapping = {
      ...mapping(103, 3, DIESEL, 0.95),
      unit: 'l',
      converted_quantity: null,
      attention: ['unit_mismatch'],
    }
    const calls = fakeBackend({
      'GET /api/v1/datapoints/3/activities': [activity(3, 'Diesel', 'l')],
      'GET /api/v1/datapoints/3/mappings?sort=attention': [r],
      'GET /api/v1/datapoints/3/audit-log': [],
      'PUT /api/v1/mappings/103/conversion': () => ({
        status: 200,
        body: {
          ...r,
          attention: [],
          converted_quantity: 72,
          conversion: { from_unit: 'l', to_unit: 'MJ', factor: 36, source: 'Datasheet', automatic: false },
        },
      }),
    })
    render(<ReviewPage datapoint={DP} />)
    expect(await screen.findByText('unit differs')).toBeInTheDocument()
    // 单位不同 → 不算常规：快速确认这一档的按钮选不了（要先填换算）
    expect(screen.getByRole('button', { name: 'Select 0' })).toBeDisabled()
    openOptions('Diesel')
    expect(await screen.findByText('l → MJ: add a conversion')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Add conversion' }))
    fireEvent.change(await screen.findByLabelText('Conversion factor'), { target: { value: '36' } })
    fireEvent.change(screen.getByLabelText('Source or assumption'), { target: { value: 'Datasheet' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Saved: 1 l = 36 MJ for Diesel')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({ factor: 36, source: 'Datasheet' })
    expect(screen.getByText('= 72 MJ')).toBeInTheDocument()
  })

  it('skips rows that still need a unit conversion when accepting in bulk', async () => {
    const DIESEL: Factor = { id: 14, code: 'E00010', name: 'diesel, burned', unit: 'MJ', geography: 'GLO', source: 'ecoinvent' }
    const diesel: Mapping = { ...mapping(103, 3, DIESEL, 0.95), unit: 'l', converted_quantity: null, attention: ['unit_mismatch'] }
    const calls = fakeBackend({
      'GET /api/v1/datapoints/3/activities': [...ACTIVITIES, activity(3, 'Diesel', 'l')],
      'GET /api/v1/datapoints/3/mappings?sort=attention': [...MAPPINGS, diesel],
      'POST /api/v1/datapoints/3/mappings/confirm': () => ({ status: 200, body: { confirmed: 1, skipped: [] } }),
    })
    render(<ReviewPage datapoint={DP} />)
    await screen.findByText('Grid electricity')
    fireEvent.click(screen.getByLabelText('Select Paper'))
    // 只勾了不用换算的行：操作条不提示
    expect(screen.queryByText(/will stay open/)).not.toBeInTheDocument()
    fireEvent.click(screen.getByLabelText('Select Diesel'))
    // 勾了要先填换算的行：说明它会被跳过
    expect(screen.getByText('1 of 2 needs a unit conversion and will stay open')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Accept suggested factor/ }))
    expect(await screen.findByText(/Accepted 1 suggestion; 1 skipped/)).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ mapping_ids: [102] })
  })

  it('says before accepting when a selected row has no suggested factor and will stay open', async () => {
    const none: Mapping = { ...mapping(104, 4, MAPPINGS[0].chosen!, 0.5), chosen: null, confidence: null, no_suitable_factor: true, attention: ['no_suitable_factor'] }
    fakeBackend({
      'GET /api/v1/datapoints/3/activities': [...ACTIVITIES, activity(4, 'No transport', 'person*km')],
      'GET /api/v1/datapoints/3/mappings?sort=attention': [...MAPPINGS, none],
    })
    render(<ReviewPage datapoint={DP} />)
    await screen.findByText('Grid electricity')
    fireEvent.click(screen.getByLabelText('Select Paper'))
    fireEvent.click(screen.getByLabelText('Select No transport'))
    expect(screen.getByText('1 of 2 has no suggested factor and will stay open')).toBeInTheDocument()
  })

  it('opens the activity chosen on the results page', async () => {
    backend()
    render(<ReviewPage datapoint={DP} focusActivityId={2} />)
    expect(await screen.findByRole('list', { name: 'Agent suggestions' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Options for Paper' })).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('button', { name: 'Options for Electricity' })).toHaveAttribute('aria-expanded', 'false')
  })

  it('explains what to do when nothing has been matched yet', async () => {
    fakeBackend({
      'GET /api/v1/datapoints/3/activities': ACTIVITIES,
      'GET /api/v1/datapoints/3/mappings?sort=attention': [],
    })
    render(<ReviewPage datapoint={DP} />)
    expect(await screen.findByText(/No suggested factors yet/)).toBeInTheDocument()
    // 12/16：还没有建议时，空白处就是匹配按钮；点了先确认，取消不运行
    fireEvent.click(screen.getByRole('button', { name: /Match emission factors/ }))
    expect(await screen.findByRole('dialog')).toHaveTextContent('Match factors for')
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  })

  it('asks for activities first when the study has none', async () => {
    fakeBackend({
      'GET /api/v1/datapoints/3/activities': [],
      'GET /api/v1/datapoints/3/mappings?sort=attention': [],
    })
    render(<ReviewPage datapoint={DP} />)
    expect(await screen.findByText(/No activities yet/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Match emission factors/ })).not.toBeInTheDocument()
  })
})

// 12/21 审核分流
const CALIBRATION = {
  activities: 361, top1_accuracy: 0.67, auroc: 0.86, ece: 0.15, target: 0.9, lowest_threshold_meeting_target: 0.88,
  bins: [
    { range: [0, 0.6], n: 50, mean_confidence: 0.49, accuracy: 0.32, ci95: [0.2, 0.46] },
    { range: [0.7, 0.8], n: 48, mean_confidence: 0.73, accuracy: 0.31, ci95: [0.2, 0.45] },
    { range: [0.8, 0.85], n: 18, mean_confidence: 0.82, accuracy: 0.78, ci95: [0.55, 0.91] },
    { range: [0.85, 0.9], n: 52, mean_confidence: 0.86, accuracy: 0.69, ci95: [0.56, 0.8] },
  ],
  thresholds: [{ threshold: 0.9, share: 0.46, n: 165, accuracy: 0.945 }],
}
const SUGGESTION = (n: number, f: Factor) => ({ rank: n, confidence: 0.5, reason: `reason ${n}`, factor: f })

describe('ReviewPage triage (12/21)', () => {
  const three = [
    mapping(101, 1, GRID, 0.6),
    { ...mapping(102, 2, PAPER, 0.85), suggestions: [SUGGESTION(1, PAPER), SUGGESTION(2, MARKET), SUGGESTION(3, GRID)] },
    mapping(103, 3, GRID, 0.95),
  ]
  const acts = [...ACTIVITIES, activity(3, 'Lighting', 'kWh')]
  const triageBackend = (evaluation: unknown) =>
    fakeBackend({
      'GET /api/v1/datapoints/3/activities': acts,
      'GET /api/v1/datapoints/3/mappings?sort=attention': three,
      'GET /api/v1/datapoints/3/audit-log': [],
      'GET /api/v1/ai-evaluation': evaluation,
    })

  it('counts the three groups and shows how often each matched in the evaluation', async () => {
    triageBackend({ model: 'deepseek', calibration: CALIBRATION, badcases: null, harmonization: null, run_costs: null, memory: null })
    render(<ReviewPage datapoint={DP} />)
    const triage = await screen.findByRole('region', { name: 'Review triage' })
    expect(within(triage).getByRole('button', { name: 'Select these 1' })).toBeInTheDocument()
    expect(within(triage).getAllByRole('button', { name: 'Show these 1' })).toHaveLength(2) // 比较、仔细审各 1 条
    // ≥ 0.9：阈值表的 94.5%；0.8–0.9：两个分组按条数合并 (0.78×18 + 0.69×52) / 70 ≈ 71%；< 0.8：(0.32×50 + 0.31×48) / 98 ≈ 32%
    expect(await within(triage).findByText('≈ 95% right')).toBeInTheDocument()
    expect(within(triage).getByText('≈ 71% right')).toBeInTheDocument()
    expect(within(triage).getByText('≈ 32% right')).toBeInTheDocument()
  })

  it('leaves the accuracy out when the evaluation has not been run', async () => {
    triageBackend({ model: null, calibration: null, badcases: null, harmonization: null, run_costs: null, memory: null })
    render(<ReviewPage datapoint={DP} />)
    await screen.findByRole('region', { name: 'Review triage' })
    expect(screen.queryByText(/% right$/)).not.toBeInTheDocument()
  })

  it('opens the compare group with the three suggestions side by side', async () => {
    triageBackend({ model: null, calibration: null, badcases: null, harmonization: null, run_costs: null, memory: null })
    render(<ReviewPage datapoint={DP} />)
    await screen.findByText('Lighting')
    fireEvent.click(screen.getByText('Compare'))
    expect(screen.queryByText('Lighting')).not.toBeInTheDocument()
    expect(screen.getByText(/three suggestions side by side/)).toBeInTheDocument()
    // 展开了：三个建议都在，提示说比较第 2、3 个
    expect(await screen.findByText('reason 2')).toBeInTheDocument()
    expect(screen.getByText(/the right factor is often the second or third suggestion/)).toBeInTheDocument()
    expect(screen.getByText('reason 3')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Options for Paper' })).toHaveAttribute('aria-expanded', 'true')
    // 回到 All：收起
    fireEvent.click(screen.getByText('All'))
    expect(screen.getByRole('button', { name: 'Options for Paper' })).toHaveAttribute('aria-expanded', 'false')
  })

  it('shows Done for a group that has nothing left and hides the card when all are reviewed', async () => {
    const reviewed = three.map((m) => ({ ...m, status: 'approved' as const, attention: [] }))
    fakeBackend({
      'GET /api/v1/datapoints/3/activities': acts,
      'GET /api/v1/datapoints/3/mappings?sort=attention': [three[0], reviewed[1], reviewed[2]],
      'GET /api/v1/datapoints/3/audit-log': [],
    })
    const { unmount } = render(<ReviewPage datapoint={DP} />)
    const triage = await screen.findByRole('region', { name: 'Review triage' })
    expect(within(triage).getAllByText('Done')).toHaveLength(2)
    unmount()
    fakeBackend({
      'GET /api/v1/datapoints/3/activities': acts,
      'GET /api/v1/datapoints/3/mappings?sort=attention': reviewed,
      'GET /api/v1/datapoints/3/audit-log': [],
    })
    render(<ReviewPage datapoint={DP} />)
    await screen.findByText('Lighting')
    expect(screen.queryByRole('region', { name: 'Review triage' })).not.toBeInTheDocument()
  })
})
