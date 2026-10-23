import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ExportButtons from './ExportButtons'

const URL_BASE = '/api/v1/datapoints/3/export'

function stubFetch(handler: (url: string) => Response) {
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      calls.push(url)
      return handler(url)
    }),
  )
  return calls
}

const file = () =>
  new Response('xlsx bytes', {
    status: 200,
    headers: { 'Content-Disposition': 'attachment; filename="D1_lca_export.xlsx"' },
  })

beforeEach(() => {
  // jsdom 没有这两个函数（浏览器才有）
  URL.createObjectURL = vi.fn(() => 'blob:x')
  URL.revokeObjectURL = vi.fn()
  // jsdom 不会真的下载：把“点下载链接”换成假的（否则会打印 navigation not implemented）
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

// 点 Export 打开菜单，再选格式
async function pick(format: 'Excel' | 'JSON') {
  fireEvent.click(screen.getByRole('button', { name: /Export/ }))
  fireEvent.click(await screen.findByText(format))
}

describe('ExportButtons', () => {
  it('downloads the file when everything is reviewed', async () => {
    const calls = stubFetch(() => file())
    render(<ExportButtons datapointId={3} />)
    await pick('Excel')
    expect(await screen.findByText('Exported D1_lca_export.xlsx')).toBeInTheDocument()
    expect(calls).toEqual([`${URL_BASE}?format=xlsx&allow_open=false`])
    expect(URL.createObjectURL).toHaveBeenCalled()
    expect(HTMLAnchorElement.prototype.click).toHaveBeenCalledTimes(1) // 触发了下载
  })

  it('asks before exporting unreviewed rows and then exports with allow_open', async () => {
    const calls = stubFetch((url) =>
      url.includes('allow_open=true')
        ? file()
        : new Response(JSON.stringify({ code: 'unreviewed_rows', message: '2 flows…', unreviewed: 2 }), {
            status: 409,
          }),
    )
    render(<ExportButtons datapointId={3} />)
    await pick('Excel')
    // antd 的确认框里标题出现两次（一个给读屏软件）
    expect((await screen.findAllByText('2 flows are not reviewed yet')).length).toBeGreaterThan(0)
    fireEvent.click(screen.getByRole('button', { name: 'Export anyway' }))
    await waitFor(() => expect(calls).toContain(`${URL_BASE}?format=xlsx&allow_open=true`))
    expect(await screen.findByText('Exported D1_lca_export.xlsx')).toBeInTheDocument()
  })

  it('shows the reason when the export is refused', async () => {
    stubFetch(
      () =>
        new Response(JSON.stringify({ code: 'goal_scope_incomplete', message: 'Set the functional unit first.' }), {
          status: 409,
        }),
    )
    render(<ExportButtons datapointId={3} />)
    await pick('JSON')
    expect(await screen.findByText('Set the functional unit first.')).toBeInTheDocument()
  })
})
