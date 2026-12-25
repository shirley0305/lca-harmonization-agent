import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import StudyBar from './StudyBar'
import { fakeBackend } from './testUtils'

const PROJECT = { id: 1, name: 'Security services', created_at: '2026-10-16T00:00:00Z', datapoint_count: 1 }
const L5 = { id: 7, project_id: 1, name: 'L5', goal_scope_complete: false }

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('StudyBar', () => {
  it('selects the first project and datapoint and reports it', async () => {
    fakeBackend({
      'GET /api/v1/projects': [PROJECT],
      'GET /api/v1/projects/1/datapoints': [L5],
    })
    const onSelect = vi.fn()
    render(<StudyBar onSelect={onSelect} />)
    await waitFor(() => expect(onSelect).toHaveBeenLastCalledWith(L5))
  })

  // 12/21：刷新后回到上次的研究（记在浏览器里）；记住的那个不在了就选第一个
  it('reopens the study chosen last time', async () => {
    const PRO = { id: 8, project_id: 1, name: 'Contract 2', goal_scope_complete: true }
    localStorage.setItem('cradle.last-study', JSON.stringify({ projectId: 1, datapointId: 8 }))
    fakeBackend({
      'GET /api/v1/projects': [PROJECT],
      'GET /api/v1/projects/1/datapoints': [L5, PRO],
    })
    const onSelect = vi.fn()
    render(<StudyBar onSelect={onSelect} />)
    await waitFor(() => expect(onSelect).toHaveBeenLastCalledWith(PRO))
  })

  it('creates a project and then a datapoint in it', async () => {
    const calls = fakeBackend({
      'GET /api/v1/projects': [],
      'POST /api/v1/projects': { ...PROJECT, datapoint_count: 0 },
      'GET /api/v1/projects/1/datapoints': [],
      'POST /api/v1/projects/1/datapoints': L5,
    })
    const onSelect = vi.fn()
    const onCreated = vi.fn()
    render(<StudyBar onSelect={onSelect} onCreated={onCreated} />)

    fireEvent.click(screen.getAllByRole('button', { name: '+ New' })[0])
    fireEvent.change(await screen.findByLabelText('New project name'), {
      target: { value: 'Security services' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    await waitFor(() => expect(screen.getAllByRole('button', { name: '+ New' })[1]).not.toBeDisabled())

    fireEvent.click(screen.getAllByRole('button', { name: '+ New' })[1])
    fireEvent.change(await screen.findByLabelText('New datapoint name'), { target: { value: 'L5' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))

    await waitFor(() => expect(onSelect).toHaveBeenLastCalledWith(L5))
    // 12/21：新建 datapoint 后通知 App（App 直接打开 Inventory 去导入）
    expect(onCreated).toHaveBeenCalledWith(L5)
    expect(calls.filter((c) => c.method === 'POST').map((c) => c.body)).toEqual([
      { name: 'Security services' },
      { name: 'L5' },
    ])
  })
})
