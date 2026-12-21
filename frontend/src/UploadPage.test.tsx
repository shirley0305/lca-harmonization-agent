import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import UploadPage from './UploadPage'
import { columnLetter } from './format'
import type { FilePreview } from './api'
import { fakeBackend } from './testUtils'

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

// 模拟用户选了一个文件：找到页面上的 <input type="file">，触发 change
function chooseFile(name = 'sample.xlsx') {
  const input = document.querySelector('input[type="file"]') as HTMLInputElement
  const file = new File(['fake content'], name)
  fireEvent.change(input, { target: { files: [file] } })
}

afterEach(() => {
  vi.unstubAllGlobals()
})

const DP = { id: 3, project_id: 1, name: 'D1', goal_scope_complete: false }
// 一个还没有导入过文件的 datapoint
const EMPTY_DP = { 'GET /api/v1/datapoints/3/files': [], 'GET /api/v1/datapoints/3/activities': [] }

describe('columnLetter', () => {
  it('names columns like Excel', () => {
    expect([0, 1, 25, 26, 27, 51, 52].map(columnLetter)).toEqual([
      'A', 'B', 'Z', 'AA', 'AB', 'AZ', 'BA',
    ])
  })
})

describe('UploadPage', () => {
  it('uploads the file and shows the rows with Excel row numbers', async () => {
    const calls = fakeBackend({ ...EMPTY_DP, 'POST /api/v1/files/preview': PREVIEW })
    render(<UploadPage datapoint={DP} />)

    chooseFile()

    expect(await screen.findByText('Electricity')).toBeInTheDocument()
    expect(screen.getByText('0.539983')).toBeInTheDocument() // 长小数显示 6 位有效数字
    expect(screen.getByText(/Showing the first 2 rows/)).toBeInTheDocument()
    // 发出的请求：POST 到预览接口，body 是 FormData（multipart）
    const post = calls.find((c) => c.url === '/api/v1/files/preview')
    expect(post?.method).toBe('POST')
    expect(post?.body).toBeInstanceOf(FormData)
  })

  it('asks the backend again when another sheet is chosen', async () => {
    const calls = fakeBackend({
      ...EMPTY_DP,
      'POST /api/v1/files/preview': PREVIEW,
      'POST /api/v1/files/preview?sheet=EF': PREVIEW,
    })
    render(<UploadPage datapoint={DP} />)
    chooseFile()
    await screen.findByText('Electricity')

    // 打开工作表下拉框，选 EF
    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Sheet' }))
    fireEvent.click(await screen.findByTitle('EF'))

    // 每次预览后还会问一次“认不认得这张表”（/files/columns），这里只看预览请求
    const previews = () => calls.map((c) => c.url).filter((u) => u.includes('/preview'))
    await waitFor(() => expect(previews()).toHaveLength(2))
    expect(previews()[1]).toBe('/api/v1/files/preview?sheet=EF')
  })

  it('shows the message from the backend when the file is rejected', async () => {
    fakeBackend({
      ...EMPTY_DP,
      'POST /api/v1/files/preview': () => ({
        status: 422,
        body: { code: 'unsupported_file_type', message: "Unsupported file type '.txt'." },
      }),
    })
    render(<UploadPage datapoint={DP} />)
    chooseFile('notes.txt')
    expect(await screen.findByText("Unsupported file type '.txt'.")).toBeInTheDocument()
  })

  it('says so when the backend is not reachable', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('connection refused'))))
    render(<UploadPage datapoint={DP} />)
    chooseFile()
    expect(await screen.findByText('Backend not reachable.')).toBeInTheDocument()
  })
})

describe('UploadPage import (#7)', () => {
  const ACTIVITIES = [
    {
      id: 1, source_file_id: 1, source_row: 7, name: 'Laptop', quantity: 0.5, unit: 'unit',
      std_quantity: 0.5, std_unit: 'unit',
      flow_type: 'input', category: 'Electricity (Office)', stage: 'Operations', stage_id: 2, process_id: 2,
    },
    {
      id: 2, source_file_id: 1, source_row: 9, name: 'Waste (laptop)', quantity: 1.2, unit: 'kg',
      std_quantity: 1.2, std_unit: 'kg',
      flow_type: 'output', category: null, stage: 'Demobilisation', stage_id: null, process_id: 3,
    },
  ]
  const RESULT = {
    source_file_id: 1, sheet: 'Matrix ISO', layout: 'iso_matrix', activities: 2, links: 1,
    stages: ['Operations', 'Demobilisation'], stages_adopted: false, replaced: false,
    unmatched_stages: ['Demobilisation'],
    reference_flow: { name: 'Service', unit: 'm2*man-day', conversion_factor: 500 },
    empty_rows: 1,
    warnings: ['Stages in the file but not in the goal and scope: Demobilisation.'],
  }

  const FILES = [
    {
      id: 1, filename: 'matrix.xlsx', layout: 'iso_matrix', sheet: 'Matrix ISO',
      uploaded_at: '2026-10-18T08:00:00Z', activities: 2,
    },
  ]

  it('asks to choose a study first when there is no datapoint', () => {
    fakeBackend({})
    render(<UploadPage datapoint={null} />)
    // 和其他页一样的提示；不显示拖放区和 Import file（反正导入不了）
    expect(screen.getByText(/Create a project and a datapoint in the side bar/)).toBeInTheDocument()
    expect(document.querySelector('input[type="file"]')).toBeNull()
    expect(screen.queryByRole('button', { name: /Import file/ })).not.toBeInTheDocument()
  })

  it('imports the matrix, shows the summary and the activity list', async () => {
    let imported = false
    const calls = fakeBackend({
      'GET /api/v1/datapoints/3/files': FILES,
      'GET /api/v1/datapoints/3/activities': () => ({
        status: 200,
        body: imported ? ACTIVITIES : [],
      }),
      'POST /api/v1/files/preview': PREVIEW,
      'POST /api/v1/datapoints/3/files?sheet=Inventory': () => {
        imported = true
        return { status: 201, body: RESULT }
      },
    })
    const onImported = vi.fn()
    render(<UploadPage datapoint={DP} onImported={onImported} />)
    chooseFile()
    await screen.findByText('Electricity')

    fireEvent.click(screen.getByRole('button', { name: 'Import activities into D1' }))

    expect(await screen.findByText(/Imported 2 activities and 1 stage links/)).toBeInTheDocument()
    expect(screen.getByText(/1 unit = 500 m2\*man-day/)).toBeInTheDocument()
    expect(screen.getByText(/not in the goal and scope: Demobilisation/)).toBeInTheDocument()
    expect((await screen.findAllByText(/^\d\/2$/)).length).toBeGreaterThan(0) // Category 列标题上的分类状态
    // 导入后直接看活动清单，摘要在上方；预览和导入按钮收起，不会重复导入
    expect(await screen.findByText('Waste (laptop)')).toBeInTheDocument()
    expect(screen.queryByText('Electricity')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Import activities/ })).not.toBeInTheDocument()
    expect(onImported).toHaveBeenCalledOnce()
    const post = calls.find((c) => c.method === 'POST' && c.url === '/api/v1/datapoints/3/files?sheet=Inventory')
    expect(post?.body).toBeInstanceOf(FormData)
  })

  it('says when the import replaced an earlier one of the same file', async () => {
    fakeBackend({
      'GET /api/v1/datapoints/3/files': FILES,
      'GET /api/v1/datapoints/3/activities': ACTIVITIES,
      'POST /api/v1/files/preview': PREVIEW,
      'POST /api/v1/datapoints/3/files?sheet=Inventory': () => ({ status: 201, body: { ...RESULT, replaced: true } }),
    })
    render(<UploadPage datapoint={DP} />)
    chooseFile()
    await screen.findByText('Electricity')
    fireEvent.click(screen.getByRole('button', { name: 'Import activities into D1' }))
    expect(await screen.findByText('Replaced the previous import of this file.')).toBeInTheDocument()
  })

  it('describes an activity list without stage links', async () => {
    fakeBackend({
      'GET /api/v1/datapoints/3/files': FILES,
      'GET /api/v1/datapoints/3/activities': ACTIVITIES,
      'POST /api/v1/files/preview': PREVIEW,
      'POST /api/v1/datapoints/3/files?sheet=Inventory': () => ({
        status: 201,
        body: { ...RESULT, layout: 'activity_list', links: 0, reference_flow: null, warnings: [] },
      }),
    })
    render(<UploadPage datapoint={DP} />)
    chooseFile()
    await screen.findByText('Electricity')
    fireEvent.click(screen.getByRole('button', { name: 'Import activities into D1' }))
    expect(await screen.findByText("Imported 2 activities from 'Matrix ISO'.")).toBeInTheDocument()
    expect(screen.getByText(/Activity list layout/)).toBeInTheDocument()
  })

  it('describes an LCA report and the tables it read', async () => {
    fakeBackend({
      'GET /api/v1/datapoints/3/files': FILES,
      'GET /api/v1/datapoints/3/activities': ACTIVITIES,
      'POST /api/v1/files/preview': PREVIEW,
      'POST /api/v1/datapoints/3/files?sheet=Inventory': () => ({
        status: 201,
        body: { ...RESULT, sheet: 'Tables 2–8', layout: 'report_tables', reference_flow: null, warnings: [] },
      }),
    })
    render(<UploadPage datapoint={DP} />)
    chooseFile()
    await screen.findByText('Electricity')
    fireEvent.click(screen.getByRole('button', { name: 'Import activities into D1' }))
    expect(await screen.findByText(/LCA report: read the inventory tables \(Tables 2–8\)/)).toBeInTheDocument()
  })

  it('imports the sheet chosen in the preview and describes a calculation sheet', async () => {
    const calls = fakeBackend({
      'GET /api/v1/datapoints/3/files': FILES,
      'GET /api/v1/datapoints/3/activities': ACTIVITIES,
      'POST /api/v1/files/preview': PREVIEW,
      'POST /api/v1/files/preview?sheet=EF': { ...PREVIEW, sheet: 'EF' },
      'POST /api/v1/datapoints/3/files?sheet=EF': () => ({
        status: 201,
        body: { ...RESULT, sheet: 'EF', layout: 'calculation_sheet', reference_flow: null, warnings: [] },
      }),
    })
    render(<UploadPage datapoint={DP} />)
    chooseFile()
    await screen.findByText('Electricity')
    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Sheet' }))
    fireEvent.click(await screen.findByTitle('EF'))
    await waitFor(() => expect(calls.some((c) => c.url === '/api/v1/files/preview?sheet=EF')).toBe(true))
    await screen.findByText('Electricity')
    fireEvent.click(screen.getByRole('button', { name: 'Import activities into D1' }))
    expect(await screen.findByText(/Calculation sheet: quantities were read/)).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'POST' && c.url === '/api/v1/datapoints/3/files?sheet=EF')).toBe(true)
  })

  it('asks to confirm the columns of an unknown table and imports with that mapping', async () => {
    const CSV_PREVIEW: FilePreview = {
      ...PREVIEW,
      filename: 'acts.csv',
      file_type: 'csv',
      sheets: ['csv'],
      sheet: 'csv',
      rows: [
        { row_number: 1, cells: ['Item', 'Qty', 'Notes'] },
        { row_number: 2, cells: ['Electricity', 12, 'meter'] },
      ],
    }
    const GUESS = {
      sheet: 'csv',
      layout: null,
      header_row: 1,
      columns: [
        { index: 0, label: 'Item', role: 'name', confidence: 0.95, source: 'rule', needs_review: false },
        { index: 1, label: 'Qty', role: 'quantity', confidence: 0.5, source: 'content', needs_review: true },
        { index: 2, label: 'Notes', role: 'ignore', confidence: 0, source: 'none', needs_review: true },
      ],
      roles: {},
      warnings: ['AI suggestions are off (no LLM configured).'],
    }
    const calls = fakeBackend({
      'GET /api/v1/datapoints/3/files': FILES,
      'GET /api/v1/datapoints/3/activities': ACTIVITIES,
      'POST /api/v1/files/preview': CSV_PREVIEW,
      'POST /api/v1/files/columns?sheet=csv': GUESS,
      'POST /api/v1/datapoints/3/files?sheet=csv': () => ({
        status: 201,
        body: { ...RESULT, layout: 'mapped_table', links: 0, reference_flow: null, warnings: [] },
      }),
    })
    render(<UploadPage datapoint={DP} />)
    chooseFile('acts.csv')
    expect(await screen.findByText('Confirm the columns')).toBeInTheDocument()
    expect(screen.getAllByText('Check')).toHaveLength(2) // 拿不准的两列
    expect(screen.getByText(/AI suggestions are off/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Import activities into D1' })).not.toBeInTheDocument()

    // 把数量列改成 Unit → 没有数量列，不能导入
    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Meaning of column B' }))
    fireEvent.click(await screen.findByTitle('Unit'))
    expect(await screen.findByText(/Choose the column for: Quantity/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Import with these columns/ })).toBeDisabled()

    // 改回 Quantity → 可以导入，映射随请求发出
    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Meaning of column B' }))
    fireEvent.click(await screen.findByTitle('Quantity'))
    fireEvent.click(screen.getByRole('button', { name: /Import with these columns into D1/ }))
    expect(await screen.findByText("Imported 2 activities from 'Matrix ISO'.")).toBeInTheDocument()
    const post = calls.find((c) => c.method === 'POST' && c.url === '/api/v1/datapoints/3/files?sheet=csv')
    const form = post?.body as FormData
    expect(JSON.parse(form.get('mapping') as string)).toEqual({
      header_row: 1,
      columns: { 0: 'name', 1: 'quantity', 2: 'ignore' },
    })
  })

  it('asks again with the new header row', async () => {
    const calls = fakeBackend({
      'GET /api/v1/datapoints/3/files': FILES,
      'GET /api/v1/datapoints/3/activities': ACTIVITIES,
      'POST /api/v1/files/preview': PREVIEW,
      'POST /api/v1/files/columns?sheet=Inventory': {
        sheet: 'Inventory', layout: null, header_row: 1, roles: {}, warnings: [],
        columns: [{ index: 0, label: 'Activity', role: 'name', confidence: 0.95, source: 'rule', needs_review: false }],
      },
      'POST /api/v1/files/columns?sheet=Inventory&header_row=2': {
        sheet: 'Inventory', layout: null, header_row: 2, roles: {}, warnings: [], columns: [],
      },
    })
    render(<UploadPage datapoint={DP} />)
    chooseFile()
    const input = await screen.findByRole('spinbutton', { name: 'Header row' })
    fireEvent.change(input, { target: { value: '2' } })
    await waitFor(() =>
      expect(calls.some((c) => c.url === '/api/v1/files/columns?sheet=Inventory&header_row=2')).toBe(true),
    )
  })

  // 12/16：分类按钮在 Category 列标题旁，有文字；选了以后先确认，取消就不运行；有没分类的活动时有一句提示
  it('asks before classifying and points to the Classify button', async () => {
    const calls = fakeBackend({
      'GET /api/v1/datapoints/3/files': FILES,
      'GET /api/v1/datapoints/3/activities': ACTIVITIES,
      'POST /api/v1/datapoints/3/runs': { status: 202, body: { id: 9, kind: 'classify', status: 'queued', processed: 0, total: 2, model: null, tokens: 0, error: null } },
    })
    render(<UploadPage datapoint={DP} />)
    expect(await screen.findByText(/next to the Category heading/)).toBeInTheDocument()
    fireEvent.click(screen.getAllByRole('button', { name: 'Classify activities' })[0])
    fireEvent.click(await screen.findByText('Classify activities'))
    expect(await screen.findByRole('dialog')).toHaveTextContent('Classify 2 activities?')
    expect(screen.getAllByRole('dialog')).toHaveLength(1) // 只有一个确认框
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
  })

  it('shows activities imported earlier when the page opens', async () => {
    fakeBackend({ 'GET /api/v1/datapoints/3/files': FILES, 'GET /api/v1/datapoints/3/activities': ACTIVITIES })
    render(<UploadPage datapoint={DP} />)
    // 有活动时默认打开活动表，页头下面显示分类状态
    expect(await screen.findByText('Laptop')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Activities' })).toBeInTheDocument()
    expect(screen.getAllByText('1/2').length).toBeGreaterThan(0)
    expect(screen.getByText('1.2')).toBeInTheDocument() // Amount 列（标准化后）
    expect(screen.getByText('Output')).toBeInTheDocument() // Type 列
  })

  it('marks activities with open data issues and opens the data checks (FR-16)', async () => {
    const issue = {
      activity_id: 1, activity: 'Laptop', stage: 'Operations', process: 'Operations', source_row: 7,
      type: 'duplicate', title: 'Listed twice in the same process', message: "'Laptop' appears 2 times.", dismissed: false,
    }
    fakeBackend({
      'GET /api/v1/datapoints/3/files': FILES,
      'GET /api/v1/datapoints/3/activities': ACTIVITIES,
      'GET /api/v1/datapoints/3/data-checks': { open: 1, dismissed: 0, issues: [issue] },
    })
    render(<UploadPage datapoint={DP} />)
    // 活动名下面的琥珀色小字 + 表格上方的提示
    expect(await screen.findByText('Listed twice in the same process')).toBeInTheDocument()
    expect(screen.getByText(/1 possible data problem found/)).toBeInTheDocument()
    fireEvent.click(screen.getByText('Data checks · 1'))
    expect(await screen.findByRole('button', { name: 'Mark as OK' })).toBeInTheDocument()
  })

  it('opens how a quantity from a calculation sheet was worked out', async () => {
    fakeBackend({
      'GET /api/v1/datapoints/3/files': [{ ...FILES[0], layout: 'calculation_sheet' }],
      'GET /api/v1/datapoints/3/activities': ACTIVITIES,
      'GET /api/v1/activities/1/derivation': {
        activity_id: 1, available: true, reason: null, sheet: 'Clean (C1)', cell: 'L7', formula: '=H5*H6',
        expression: 'Laptops × Lifespan factor', quantity: 0.5, original_quantity: 0.5, unit: 'unit', steps: [],
      },
    })
    render(<UploadPage datapoint={DP} />)
    fireEvent.click(await screen.findByRole('button', { name: 'How the quantity of Laptop was worked out' }))
    expect(await screen.findByText('Laptops × Lifespan factor')).toBeInTheDocument()
  })

  it('shows no formula link for a matrix', async () => {
    fakeBackend({ 'GET /api/v1/datapoints/3/files': FILES, 'GET /api/v1/datapoints/3/activities': ACTIVITIES })
    render(<UploadPage datapoint={DP} />)
    await screen.findByText('Laptop')
    expect(screen.queryByRole('button', { name: /was worked out/ })).not.toBeInTheDocument()
  })

  it('hides the data checks when there are none', async () => {
    fakeBackend({
      'GET /api/v1/datapoints/3/files': FILES,
      'GET /api/v1/datapoints/3/activities': ACTIVITIES,
      'GET /api/v1/datapoints/3/data-checks': { open: 0, dismissed: 0, issues: [] },
    })
    render(<UploadPage datapoint={DP} />)
    await screen.findByText('Laptop')
    await waitFor(() => expect(screen.getByText('Process map')).toBeInTheDocument())
    expect(screen.queryByText(/Data checks/)).not.toBeInTheDocument()
    expect(screen.queryByText(/possible data problem/)).not.toBeInTheDocument()
  })

  it('shows the process map in its own tab', async () => {
    fakeBackend({
      'GET /api/v1/datapoints/3/files': FILES,
      'GET /api/v1/datapoints/3/activities': ACTIVITIES,
      'GET /api/v1/datapoints/3/process-map': {
        datapoint_id: 3,
        stages: [{ id: 2, name: 'Operations', seq: 1 }],
        processes: [{ id: 2, name: 'Operations', stage_id: 2, seq: 1 }],
        flows: [
          { id: 1, process_id: 2, name: 'Laptop', flow_type: 'input', quantity: 0.5, unit: 'unit', mapping_status: 'not_matched' },
        ],
        links: [],
      },
    })
    render(<UploadPage datapoint={DP} />)
    await screen.findByText('Laptop')
    fireEvent.click(screen.getByText('Process map'))
    expect(await screen.findByRole('searchbox', { name: 'Search the process map' })).toBeInTheDocument()
    expect(screen.getByText(/Read-only/)).toBeInTheDocument()
    // 图例：默认按类型上色，说明各类型和条数；切到按因子状态上色（#18）：说明各状态和条数
    expect(screen.getByText('Input (1)')).toBeInTheDocument()
    fireEvent.click(screen.getByText('Status'))
    expect(screen.getByText('Not matched yet (1)')).toBeInTheDocument()
    expect(screen.getByText('Approved (0)')).toBeInTheDocument()

    // 点图例里的阶段：选中（再点一次取消）
    const stage = screen.getByRole('button', { name: 'Operations' })
    expect(stage).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(stage)
    expect(stage).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(stage)
    expect(stage).toHaveAttribute('aria-pressed', 'false')
  })

  it('marks activities whose unit is not recognised', async () => {
    const odd = { ...ACTIVITIES[0], id: 9, name: 'Mystery', unit: 'bananas', std_quantity: null, std_unit: null }
    fakeBackend({ 'GET /api/v1/datapoints/3/files': FILES, 'GET /api/v1/datapoints/3/activities': [odd] })
    render(<UploadPage datapoint={DP} />)
    expect(await screen.findByText(/bananas · unknown unit/)).toBeInTheDocument()
  })

  it('shows the backend message when the file is not a matrix', async () => {
    fakeBackend({
      'GET /api/v1/datapoints/3/files': FILES,
      'GET /api/v1/datapoints/3/activities': [],
      'POST /api/v1/files/preview': PREVIEW,
      'POST /api/v1/datapoints/3/files?sheet=Inventory': () => ({
        status: 422,
        body: { code: 'not_a_matrix', message: 'No ISO sheet found.' },
      }),
    })
    render(<UploadPage datapoint={DP} />)
    chooseFile()
    await screen.findByText('Electricity')
    fireEvent.click(screen.getByRole('button', { name: 'Import activities into D1' }))
    expect(await screen.findByText('No ISO sheet found.')).toBeInTheDocument()
  })

  it('lists imported files and deletes one after confirming', async () => {
    let gone = false
    const calls = fakeBackend({
      'GET /api/v1/datapoints/3/files': () => ({ status: 200, body: gone ? [] : FILES }),
      'GET /api/v1/datapoints/3/activities': () => ({ status: 200, body: gone ? [] : ACTIVITIES }),
      'DELETE /api/v1/datapoints/3/files/1': () => {
        gone = true
        return { status: 200, body: { source_file_id: 1, activities_deleted: 2 } }
      },
    })
    const onImported = vi.fn()
    render(<UploadPage datapoint={DP} onImported={onImported} />)
    fireEvent.click(await screen.findByRole('button', { name: /Import file/ }))
    expect(await screen.findByText('Imported files (1)')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Delete matrix.xlsx' }))
    // 先弹出确认，还没删
    expect(await screen.findByText('Its 2 activities will be removed.')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Yes, delete' }))

    expect(await screen.findByText('Deleted the import of matrix.xlsx (2 activities).')).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByText('Imported files (1)')).not.toBeInTheDocument())
    expect(screen.getByRole('heading', { name: 'Files (0)' })).toBeInTheDocument()
    expect(onImported).toHaveBeenCalledOnce()
  })

  it('shows why a reviewed import cannot be deleted', async () => {
    fakeBackend({
      'GET /api/v1/datapoints/3/files': FILES,
      'GET /api/v1/datapoints/3/activities': ACTIVITIES,
      'DELETE /api/v1/datapoints/3/files/1': () => ({
        status: 409,
        body: { code: 'import_has_reviews', message: '1 activities from matrix.xlsx already have factor decisions.' },
      }),
    })
    render(<UploadPage datapoint={DP} />)
    fireEvent.click(await screen.findByRole('button', { name: /Import file/ }))
    fireEvent.click(await screen.findByRole('button', { name: 'Delete matrix.xlsx' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Yes, delete' }))
    expect(await screen.findByText(/already have factor decisions/)).toBeInTheDocument()
    expect(screen.getByText('Imported files (1)')).toBeInTheDocument() // 什么都没删
  })

  it('shows each category and saves a change made by hand', async () => {
    const calls = fakeBackend({
      'GET /api/v1/datapoints/3/files': FILES,
      'GET /api/v1/datapoints/3/activities': ACTIVITIES,
      'GET /api/v1/datapoints/3/runs/latest': null,
      'GET /api/v1/categories': ['Electricity (Office)', 'Waste (Office)', 'Waste (Service related)'],
      'PATCH /api/v1/activities/2': () => ({ status: 200, body: { id: 2, category: 'Waste (Service related)' } }),
    })
    render(<UploadPage datapoint={DP} />)
    expect(await screen.findByText('Electricity · Office')).toBeInTheDocument() // 类别显示成短写法
    expect(screen.getByText('Not classified')).toBeInTheDocument() // 还没分类的那条

    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Category of Waste (laptop)' }))
    fireEvent.click(await screen.findByTitle('Waste (Service related)'))

    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    const patch = calls.find((c) => c.method === 'PATCH')
    expect(patch?.body).toEqual({ category: 'Waste (Service related)' })
    expect(screen.queryByText('Not classified')).not.toBeInTheDocument()
    // 保存成功要告诉研究员
    expect(await screen.findByText('Saved: Waste (laptop) → Waste (Service related)')).toBeInTheDocument()
  })

  it('shows the GHG scope under the category and saves a change (FR-35)', async () => {
    const scope = (code: string, label: string, sure = true, by: 'rule' | 'researcher' = 'rule') => ({
      code, label, reason: 'Purchased electricity.', sure, by,
    })
    const withScope = [
      { ...ACTIVITIES[0], ghg_scope: scope('2', 'Scope 2 · Purchased electricity') },
      { ...ACTIVITIES[1], category: 'Transport (Service related)', ghg_scope: scope('3.6', 'Scope 3 · 6 Business travel', false) },
    ]
    const calls = fakeBackend({
      'GET /api/v1/datapoints/3/files': FILES,
      'GET /api/v1/datapoints/3/activities': withScope,
      'GET /api/v1/datapoints/3/runs/latest': null,
      'GET /api/v1/categories': ['Electricity (Office)', 'Transport (Service related)'],
      'GET /api/v1/ghg-scopes': [
        { code: '1', label: 'Scope 1 · Direct emissions' },
        { code: '3.6', label: 'Scope 3 · 6 Business travel' },
      ],
      'PUT /api/v1/activities/2/ghg-scope': () => ({
        status: 200,
        body: { ...withScope[1], ghg_scope: scope('1', 'Scope 1 · Direct emissions', true, 'researcher') },
      }),
    })
    render(<UploadPage datapoint={DP} />)
    expect(await screen.findByText('Scope 2 · Electricity')).toBeInTheDocument() // 表里用短名字
    expect(screen.getByText('· check')).toBeInTheDocument() // 规则拿不准：车是不是公司的
    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'GHG scope of Waste (laptop)' }))
    fireEvent.click(await screen.findByTitle('Scope 1 · Direct emissions'))
    await waitFor(() => expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({ code: '1' }))
    expect(await screen.findByText('Saved: Waste (laptop) → Scope 1 · Direct emissions')).toBeInTheDocument()
    expect(screen.queryByText('· check')).not.toBeInTheDocument()
    expect(screen.getByLabelText('edited')).toBeInTheDocument() // 研究员改过的有小绿点
  })

  it('says when a category could not be saved and shows the saved value again', async () => {
    fakeBackend({
      'GET /api/v1/datapoints/3/files': FILES,
      'GET /api/v1/datapoints/3/activities': ACTIVITIES,
      'GET /api/v1/datapoints/3/runs/latest': null,
      'GET /api/v1/categories': ['Electricity (Office)', 'Waste (Office)'],
      'PATCH /api/v1/activities/2': () => ({
        status: 422,
        body: { code: 'unknown_category', message: "'Waste (Office)' is not a category." },
      }),
    })
    render(<UploadPage datapoint={DP} />)
    fireEvent.mouseDown(await screen.findByRole('combobox', { name: 'Category of Waste (laptop)' }))
    fireEvent.click(await screen.findByTitle('Waste (Office)'))
    expect(await screen.findByText("'Waste (Office)' is not a category.")).toBeInTheDocument()
    // 重新读回后端的真实状态：这一条还是没分类
    expect(await screen.findByText('Not classified')).toBeInTheDocument()
  })

  it('shows the suggested factor of each activity with the top 3 on hover', async () => {
    const factor = (id: number, name: string) => ({
      id, code: `E0000${id}`, name, unit: 'unit', geography: 'GLO', source: 'ecoinvent',
    })
    const laptop = factor(1, 'market for computer, laptop')
    fakeBackend({
      'GET /api/v1/datapoints/3/files': FILES,
      'GET /api/v1/datapoints/3/activities': [...ACTIVITIES, { ...ACTIVITIES[0], id: 3, name: 'Earpiece' }],
      'GET /api/v1/datapoints/3/mappings?sort=activity': [
        {
          activity_id: 1, status: 'suggested', no_suitable_factor: false, no_suggestion: false, chosen: laptop,
          suggestions: [
            { rank: 1, confidence: 0.85, reason: 'Same product', factor: laptop },
            { rank: 2, confidence: 0.4, reason: 'Close', factor: factor(2, 'market for computer, desktop') },
          ],
        },
        { activity_id: 2, status: 'suggested', no_suitable_factor: true, no_suggestion: false, chosen: null, suggestions: [] },
        { activity_id: 3, status: 'suggested', no_suitable_factor: false, no_suggestion: true, chosen: null, suggestions: [] },
      ],
    })
    render(<UploadPage datapoint={DP} />)
    const matched = await screen.findByText('Suggested')
    expect(screen.getByText('No suitable factor')).toBeInTheDocument()
    expect(screen.getByText('No suggestion')).toBeInTheDocument()

    fireEvent.mouseEnter(matched) // 悬停：Agent 选的因子、Top-3 和理由
    expect(await screen.findByText('Same product')).toBeInTheDocument()
    expect(screen.getAllByText(/market for computer, laptop/).length).toBeGreaterThan(0)
    expect(screen.getByText(/market for computer, desktop/)).toBeInTheDocument()
  })

  it('filters the activities by name, stage and what needs attention', async () => {
    const laptop = { id: 1, code: 'E1', name: 'market for computer, laptop', unit: 'unit', geography: 'GLO', source: 'ecoinvent' }
    fakeBackend({
      'GET /api/v1/datapoints/3/files': FILES,
      'GET /api/v1/datapoints/3/activities': ACTIVITIES,
      'GET /api/v1/datapoints/3/mappings?sort=activity': [
        {
          activity_id: 1, status: 'suggested', no_suitable_factor: false, no_suggestion: false, chosen: laptop,
          suggestions: [{ rank: 1, confidence: 0.9, reason: 'Same product', factor: laptop }],
        },
      ],
    })
    render(<UploadPage datapoint={DP} />)
    await screen.findByText('Laptop')

    // 搜索名字
    fireEvent.change(screen.getByRole('textbox', { name: 'Search activities' }), { target: { value: 'waste' } })
    expect(screen.queryByText('Laptop')).not.toBeInTheDocument()
    expect(screen.getByText('Waste (laptop)')).toBeInTheDocument()
    expect(screen.getByText('Showing 1 of 2')).toBeInTheDocument()
    fireEvent.change(screen.getByRole('textbox', { name: 'Search activities' }), { target: { value: '' } })

    // 按阶段
    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Stage' }))
    fireEvent.click(await screen.findByTitle('Operations'))
    expect(await screen.findByText('Showing 1 of 2')).toBeInTheDocument()
    expect(screen.queryByText('Waste (laptop)')).not.toBeInTheDocument()
    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Stage' }))
    fireEvent.click(await screen.findByTitle('All stages'))

    // 只看要处理的：Waste (laptop) 没分类、没匹配、阶段对不上；Laptop 都好了
    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Show' }))
    fireEvent.click(await screen.findByTitle('Needs attention · 1'))
    expect(await screen.findByText('Waste (laptop)')).toBeInTheDocument()
    expect(screen.queryByText('Laptop')).not.toBeInTheDocument()
  })

  it('asks for a file when the datapoint has no activities yet', async () => {
    fakeBackend({ 'GET /api/v1/datapoints/3/files': [], 'GET /api/v1/datapoints/3/activities': [] })
    render(<UploadPage datapoint={DP} />)
    // 没有活动：默认打开 Files
    expect(await screen.findByRole('heading', { name: 'Files (0)' })).toBeInTheDocument()
    expect(screen.getByText(/Drop an activity file here/)).toBeInTheDocument()
    // 没有活动就没有活动表，也就没有分类菜单（12/16 方案 C）
    expect(screen.queryByRole('button', { name: 'Classify activities…' })).not.toBeInTheDocument()
  })
})
