import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import UploadPage from './UploadPage'
import { columnLetter } from './format'
import type { FilePreview } from './api'

// 一个假的后端预览结果（和后端 FilePreview 的格式一样）
const PREVIEW: FilePreview = {
  filename: 'sample.xlsx',
  file_type: 'xlsx',
  sheets: ['Inventory', 'EF'],
  sheet: 'Inventory',
  n_cols: 3,
  rows: [
    { row_number: 1, cells: ['Activity', 'Amount', 'Unit'] },
    { row_number: 2, cells: ['Electricity', 0.5399829738397909, 'kWh'] },
  ],
  truncated_rows: true,
  truncated_cols: false,
}

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

// 模拟用户选了一个文件：找到页面上的 <input type="file">，触发 change
function chooseFile(name = 'sample.xlsx') {
  const input = document.querySelector('input[type="file"]') as HTMLInputElement
  const file = new File(['fake content'], name)
  fireEvent.change(input, { target: { files: [file] } })
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('columnLetter', () => {
  it('names columns like Excel', () => {
    expect([0, 1, 25, 26, 27, 51, 52].map(columnLetter)).toEqual([
      'A', 'B', 'Z', 'AA', 'AB', 'AZ', 'BA',
    ])
  })
})

describe('UploadPage', () => {
  it('uploads the file and shows the rows with Excel row numbers', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse(PREVIEW)))
    vi.stubGlobal('fetch', fetchMock)
    render(<UploadPage />)

    chooseFile()

    expect(await screen.findByText('Electricity')).toBeInTheDocument()
    expect(screen.getByText('0.539983')).toBeInTheDocument() // 长小数显示 6 位有效数字
    expect(screen.getByText(/Showing the first 2 rows/)).toBeInTheDocument()
    // 发出的请求：POST 到预览接口，body 是 FormData（multipart）
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('/api/v1/files/preview')
    expect(init.method).toBe('POST')
    expect(init.body).toBeInstanceOf(FormData)
  })

  it('asks the backend again when another sheet is chosen', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse(PREVIEW)))
    vi.stubGlobal('fetch', fetchMock)
    render(<UploadPage />)
    chooseFile()
    await screen.findByText('Electricity')

    // 打开工作表下拉框，选 EF
    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Sheet' }))
    fireEvent.click(await screen.findByTitle('EF'))

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))
    const [url] = fetchMock.mock.calls[1] as unknown as [string]
    expect(url).toBe('/api/v1/files/preview?sheet=EF')
  })

  it('shows the message from the backend when the file is rejected', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          jsonResponse(
            { code: 'unsupported_file_type', message: "Unsupported file type '.txt'." },
            422,
          ),
        ),
      ),
    )
    render(<UploadPage />)
    chooseFile('notes.txt')
    expect(await screen.findByText("Unsupported file type '.txt'.")).toBeInTheDocument()
  })

  it('says so when the backend is not reachable', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('connection refused'))))
    render(<UploadPage />)
    chooseFile()
    expect(await screen.findByText('Backend not reachable.')).toBeInTheDocument()
  })
})
