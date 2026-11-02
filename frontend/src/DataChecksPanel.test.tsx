import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import DataChecksPanel from './DataChecksPanel'
import type { DataChecks, DataIssue } from './api'
import { fakeBackend } from './testUtils'

const issue = (id: number, extra: Partial<DataIssue>): DataIssue => ({
  activity_id: id,
  activity: `Activity ${id}`,
  stage: 'Operations',
  process: null,
  source_row: id + 3,
  type: 'sign',
  title: 'Sign reversed in the file',
  message: 'Output written as +1 in its own I/O column.',
  dismissed: false,
  ...extra,
})

const CHECKS: DataChecks = {
  open: 2,
  dismissed: 1,
  issues: [
    issue(1, { activity: 'Waste (laptop)' }),
    issue(2, { activity: 'Electricity (scrubber)', type: 'name_unit', title: 'Name and unit do not match', message: 'Electricity measured in h.' }),
    issue(3, { activity: 'Laptop', type: 'duplicate', title: 'Listed twice in the same process', dismissed: true }),
  ],
}

afterEach(() => vi.unstubAllGlobals())

describe('DataChecksPanel', () => {
  it('lists the open problems with their row, activity and reason', () => {
    render(<DataChecksPanel checks={CHECKS} onChanged={() => {}} />)
    expect(screen.getByText('Waste (laptop)')).toBeInTheDocument()
    expect(screen.getByText('Electricity measured in h.')).toBeInTheDocument()
    expect(screen.getByText('4')).toBeInTheDocument() // 原文件行号
    expect(screen.queryByText('Laptop')).not.toBeInTheDocument() // 已确认的在另一个筛选里
    fireEvent.click(screen.getByText('Marked as OK · 1'))
    expect(screen.getByText('Laptop')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Reopen' })).toBeInTheDocument()
  })

  it('marks a problem as OK only with a note', async () => {
    const after = { ...CHECKS, open: 1, dismissed: 2 }
    const calls = fakeBackend({ 'PUT /api/v1/activities/1/data-checks/sign': after })
    const onChanged = vi.fn()
    render(<DataChecksPanel checks={CHECKS} onChanged={onChanged} />)
    const row = screen.getByText('Waste (laptop)').closest('tr')!
    fireEvent.click(within(row).getByRole('button', { name: 'Mark as OK' }))
    const save = await screen.findByRole('button', { name: 'Save' })
    expect(save).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Why this is OK'), { target: { value: 'Checked with the expert' } })
    fireEvent.click(save)
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(after))
    expect(calls[0].body).toEqual({ dismissed: true, note: 'Checked with the expert' })
  })

  it('reopens a problem marked as OK', async () => {
    const calls = fakeBackend({ 'PUT /api/v1/activities/3/data-checks/duplicate': CHECKS })
    const onChanged = vi.fn()
    render(<DataChecksPanel checks={CHECKS} onChanged={onChanged} />)
    fireEvent.click(screen.getByText('Marked as OK · 1'))
    fireEvent.click(screen.getByRole('button', { name: 'Reopen' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
    expect(calls[0].body).toEqual({ dismissed: false })
  })

  it('says so when nothing is open', () => {
    render(<DataChecksPanel checks={{ open: 0, dismissed: 0, issues: [] }} onChanged={() => {}} />)
    expect(screen.getByText('No open problems in this data.')).toBeInTheDocument()
  })
})
