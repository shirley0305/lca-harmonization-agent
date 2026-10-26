import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import DataQualityPanel from './DataQualityPanel'
import type { ActivityQuality, DataQuality, DqrDimension, DqrRating } from './api'
import { fakeBackend } from './testUtils'

const DIMS: DqrDimension[] = ['technological', 'temporal', 'geographical', 'completeness', 'reliability']
const URL = 'GET /api/v1/datapoints/3/data-quality?category=gwp100'

const rule = (score: number | null, reason = `rule reason ${score}`): DqrRating => ({
  score,
  reason,
  by: 'rule',
  suggested_score: score,
  suggested_reason: reason,
})

function flow(id: number, name: string, share: number | null, scores: number[], extra?: Partial<ActivityQuality>): ActivityQuality {
  return {
    activity_id: id,
    name,
    stage: 'Operations',
    factor: `factor ${id}`,
    factor_geography: 'SG',
    impact: share,
    share,
    ratings: Object.fromEntries(DIMS.map((d, i) => [d, rule(scores[i])])) as Record<DqrDimension, DqrRating>,
    ...extra,
  }
}

const LAPTOP = flow(2, 'Laptop', 0.5, [3, 1, 4, 2, 2], { factor_geography: 'GLO' })
LAPTOP.ratings.reliability = {
  score: 3,
  reason: 'Estimated from guard posts',
  by: 'researcher',
  suggested_score: 2,
  suggested_reason: 'Company-provided records.',
}

const DATA: DataQuality = {
  datapoint_id: 3,
  dimensions: DIMS,
  activities: [
    flow(1, 'Electricity', 0.125, [2, 1, 1, 2, 2]),
    LAPTOP,
    flow(3, 'Commute', 0.125, [3, 1, 3, 2, 4]),
    flow(4, 'Stationery', 0.25, [4, 1, 1, 2, 2]),
    flow(5, 'Paper', null, [0, 0, 0, 2, 2]), // 没算进结果：不列出
  ],
  summary: {
    category: 'gwp100',
    dimensions: {
      technological: { score: 3.125, flows: 4 },
      temporal: { score: 1, flows: 4 },
      geographical: { score: 2.75, flows: 4 },
      completeness: { score: 2, flows: 4 },
      reliability: { score: 2.25, flows: 4 },
    },
  },
  note: null,
}

afterEach(() => {
  vi.unstubAllGlobals()
})

const show = () => render(<DataQualityPanel datapointId={3} category="gwp100" shortName="GWP100" />)
const rowNames = () =>
  screen
    .getAllByRole('row')
    .slice(1)
    .map((r) => r.querySelector('td span')?.textContent)

describe('DataQualityPanel', () => {
  it('shows the weighted study scores and the rated flows, largest first', async () => {
    fakeBackend({ [URL]: DATA })
    show()
    expect(await screen.findByText('3.1')).toBeInTheDocument() // 技术 3.125
    expect(screen.getByText('2.8')).toBeInTheDocument()
    expect(screen.getByText(/4 of 5 flows rated/)).toBeInTheDocument()
    expect(rowNames()).toEqual(['Laptop', 'Stationery', 'Electricity', 'Commute']) // Paper 没算进结果
    expect(screen.getByText('50.0%')).toBeInTheDocument()
    expect(screen.getByText('factor 2 (GLO)', { exact: false })).toBeInTheDocument()
    expect(screen.getAllByLabelText('edited')).toHaveLength(1) // 研究员改过的分有小圆点
  })

  it('filters to scores of 4–5 and to edited flows', async () => {
    fakeBackend({ [URL]: DATA })
    show()
    fireEvent.click(await screen.findByText('Score 4–5 (3)'))
    expect(rowNames()).toEqual(['Laptop', 'Stationery', 'Commute'])
    fireEvent.click(screen.getByText('Edited (1)'))
    expect(rowNames()).toEqual(['Laptop'])
  })

  it('needs a reason before a changed score can be saved', async () => {
    const calls = fakeBackend({
      [URL]: DATA,
      'PUT /api/v1/activities/1/data-quality': () => ({ status: 200, body: DATA.activities[0] }),
    })
    show()
    fireEvent.click(await screen.findByText('Electricity'))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getAllByText('Suggested 1 ·').length).toBeGreaterThan(0) // 规则的建议和理由
    expect(within(dialog).getAllByText('rule reason 1').length).toBeGreaterThan(0)
    fireEvent.click(within(within(dialog).getByLabelText('Temporal')).getByText('3'))
    expect(within(dialog).getByText('Edited')).toBeInTheDocument()
    const save = within(dialog).getByRole('button', { name: 'Save' })
    expect(save).toBeDisabled() // 还没写理由
    fireEvent.change(within(dialog).getByLabelText('Reason for Temporal'), { target: { value: 'Survey from 2021' } })
    expect(save).toBeEnabled()
    fireEvent.click(save)
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const put = calls.find((c) => c.method === 'PUT')
    expect(put?.url).toBe('/api/v1/activities/1/data-quality')
    expect(put?.body).toEqual({ temporal: { score: 3, reason: 'Survey from 2021' } })
    await waitFor(() => expect(calls.filter((c) => c.method === 'GET')).toHaveLength(2)) // 保存后重新读取
  })

  it('goes back to the suggestion for an edited score', async () => {
    const calls = fakeBackend({
      [URL]: DATA,
      'PUT /api/v1/activities/2/data-quality': () => ({ status: 200, body: LAPTOP }),
    })
    show()
    fireEvent.click(await screen.findByText('Laptop'))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByDisplayValue('Estimated from guard posts')).toBeInTheDocument()
    expect(within(dialog).getByText(/Suggested 2 · Company-provided records/)).toBeInTheDocument()
    fireEvent.click(within(dialog).getByText('Use suggestion'))
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({ reliability: null }))
  })

  it('says what is missing when the goal and scope is incomplete', async () => {
    fakeBackend({ [URL]: { ...DATA, summary: null, note: 'Complete the goal and scope first.' } })
    show()
    expect(await screen.findByText('Complete the goal and scope first.')).toBeInTheDocument()
  })

  it('lists the ten largest flows first', async () => {
    const many = Array.from({ length: 12 }, (_, i) => flow(10 + i, `Flow ${i + 1}`, (12 - i) / 100, [2, 1, 1, 2, 2]))
    fakeBackend({ [URL]: { ...DATA, activities: many } })
    show()
    await screen.findByText('Flow 1')
    expect(rowNames()).toHaveLength(10)
    fireEvent.click(screen.getByText(/Show all 12 rated flows/))
    expect(rowNames()).toHaveLength(12)
  })
})
