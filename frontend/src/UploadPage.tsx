import { useEffect, useMemo, useRef, useState } from 'react'
import {
  Alert,
  Button,
  Empty,
  Input,
  message,
  Modal,
  Popconfirm,
  Segmented,
  Select,
  Space,
  Spin,
  Table,
  Typography,
  Upload,
} from 'antd'
import type { TableColumnsType } from 'antd'
import {
  ApiError,
  deleteImport,
  getDataChecks,
  guessColumns,
  importMatrix,
  listActivities,
  listCategories,
  listGhgScopes,
  setGhgScope,
  listImportedFiles,
  listMappings,
  previewFile,
  setCategory,
  type Activity,
  type ColumnGuessResult,
  type ColumnMapping,
  type DataChecks,
  type DataIssue,
  type Datapoint,
  type FilePreview,
  type ImportedFile,
  type Mapping,
  type ImportResult,
  type PreviewRow,
} from './api'
import ActivityTable from './ActivityTable'
import { RunMenu } from './AgentRunPanel'
import { runConfirmText, useAgentRun } from './agentRun'
import ColumnMappingCard from './ColumnMappingCard'
import DataChecksPanel from './DataChecksPanel'
import DerivationDrawer from './DerivationDrawer'
import ProcessMapView from './ProcessMapView'
import { columnLetter, formatCell, shareText } from './format'
import Icon from './Icon'
import type { Go } from './pages'
import { C } from './theme'
import { ArrowLink, CalmNote, Card, ContinueButton, NoStudy, PageHeader } from './ui'
import { REVIEWER_CANNOT, useCanEdit } from './user'

// 第 2 步 Inventory（Detailed Design 第 4 节 Page 1；10/23 照“舒适版”效果图）：
// 分类在活动表 Category 列标题上（12/16 方案 C；Match factors 在 Match & review 页）；页头下面一张 Activities 卡片：
// Table / Process map / Data checks（FR-16，自动发现的数据问题）切换、搜索和筛选、活动表。Files（#6 原样预览 → #7 导入、导入过的文件）
// 从页头的 Import file（审核人是 Files）进入。

function buildColumns(nCols: number): TableColumnsType<PreviewRow> {
  const rowNumber = {
    title: '#',
    dataIndex: 'row_number',
    key: 'row',
    width: 56,
    fixed: 'left' as const, // 横向滚动时行号固定在左边
  }
  const cells = Array.from({ length: nCols }, (_, i) => ({
    title: columnLetter(i),
    key: `c${i}`,
    width: 140,
    ellipsis: true, // 太长的文字显示省略号，鼠标悬停可看全文
    render: (_: unknown, row: PreviewRow) => formatCell(row.cells[i]),
  }))
  return [rowNumber, ...cells]
}

interface Props {
  datapoint?: Datapoint | null // 没选 datapoint 时只提示先选研究
  onImported?: () => void // 导入、分类、匹配后通知 App（侧栏状态、阶段可能变了）
  go?: Go
}

function ImportSummary({ result, onClose }: { result: ImportResult; onClose?: () => void }) {
  const ref = result.reference_flow
  const isList = result.layout === 'activity_list'
  const isCalc = result.layout === 'calculation_sheet'
  const isMapped = result.layout === 'mapped_table'
  const isReport = result.layout === 'report_tables'
  return (
    <Alert
      type={result.warnings.length > 0 ? 'warning' : 'success'}
      showIcon
      closable={onClose !== undefined}
      onClose={onClose}
      title={
        isList || isMapped || (isCalc && result.links === 0)
          ? `Imported ${result.activities} activities from '${result.sheet}'.`
          : `Imported ${result.activities} activities and ${result.links} stage links from '${result.sheet}'.`
      }
      description={
        <>
          {result.replaced && <div>Replaced the previous import of this file.</div>}
          {isList && (
            <div>Activity list layout: the file has no stage links or reference flow.</div>
          )}
          {isCalc && (
            <div>
              Calculation sheet: quantities were read from the column &lsquo;Quantity (for input into LCA
              Platform)&rsquo;. The sheet has no reference flow; set it in the goal and scope.
            </div>
          )}
          {isReport && (
            <div>
              LCA report: read the inventory tables ({result.sheet}). Quantities are as given in the report
              (often per day); set the reference flow in the goal and scope.
            </div>
          )}
          <div>
            Stages: {result.stages.join(' → ')}
            {result.stages_adopted && ' (added to the goal and scope)'}
          </div>
          {ref && (
            <div>
              Reference flow: {ref.name}
              {ref.conversion_factor !== null && ` (1 unit = ${formatCell(ref.conversion_factor)} ${ref.unit})`}
            </div>
          )}
          {/* 12/15：以前摘要里不写分摊（导入专业服务文件时用户看不出读到了），现在写明份额 */}
          {result.allocation && (
            <div>
              Allocation: {result.allocation.stage} counts {shareText(result.allocation.amount, result.allocation.total)} (
              {formatCell(result.allocation.amount)} of {formatCell(result.allocation.total)}
              {result.allocation.basis ? ` ${result.allocation.basis}` : ''})
              {result.allocation_applied ? ', saved to the goal and scope' : ', not applied: the stage already has another allocation'}
              .
            </div>
          )}
          {result.empty_rows > 0 && <div>{result.empty_rows} rows had no values and were skipped.</div>}
          {result.warnings.length > 0 && (
            <ul style={{ margin: '4px 0 0', paddingLeft: 20 }}>
              {result.warnings.map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          )}
        </>
      }
    />
  )
}

// 导入过的文件：每个一行，可以整次删除（导错了文件时用）。已审核过的后端会拒绝（409）
function ImportedFiles({
  files,
  deletingId,
  onDelete,
}: {
  files: ImportedFile[]
  deletingId: number | null
  onDelete: (f: ImportedFile) => void
}) {
  const canEdit = useCanEdit()
  const columns: TableColumnsType<ImportedFile> = [
    { title: 'File', dataIndex: 'filename', key: 'filename' },
    { title: 'Sheet', dataIndex: 'sheet', key: 'sheet' },
    { title: 'Activities', dataIndex: 'activities', key: 'activities', width: 100 },
    {
      title: 'Imported',
      key: 'uploaded_at',
      width: 200,
      render: (_: unknown, f: ImportedFile) => new Date(f.uploaded_at).toLocaleString(),
    },
    {
      title: '',
      key: 'actions',
      width: 90,
      // Popconfirm：先弹出确认，避免误点就删掉；审核人不能删，不显示这个按钮（10/31 登录）
      render: (_: unknown, f: ImportedFile) =>
        canEdit && (
          <Popconfirm
            title={`Delete this import of ${f.filename}?`}
            description={`Its ${f.activities} activities will be removed.`}
            okText="Yes, delete"
            okButtonProps={{ danger: true }}
            onConfirm={() => onDelete(f)}
          >
            <Button size="small" danger loading={deletingId === f.id} aria-label={`Delete ${f.filename}`}>
              Delete
            </Button>
          </Popconfirm>
        ),
    },
  ]
  return (
    <Table<ImportedFile>
      size="small"
      rowKey="id"
      columns={columns}
      dataSource={files}
      pagination={false}
    />
  )
}

// 还没有因子建议的活动：从没匹配过的，或上次请求失败的（“没有合适因子”是一个答案，不算）
// 一条活动要不要研究员看一眼：没分类、没有因子建议、单位认不出、阶段对不上 Goal & Scope
function needsAttention(a: Activity, m: Mapping | undefined, issues?: Map<number, DataIssue[]>) {
  return (
    issues?.has(a.id) === true || // 还没处理的数据问题（FR-16）
    a.category === null ||
    !m ||
    m.no_suggestion ||
    (a.std_unit === null && a.unit !== null) ||
    a.stage_id === null
  )
}

// 顶部的一张小卡片（Data）：图标 + 名字 + 状态，右边一个按钮
export default function UploadPage({ datapoint, onImported, go }: Props) {
  // 页面上会变的东西都放在 state 里：选中的文件、预览结果、是否在加载、错误信息
  const canEdit = useCanEdit() // 审核人不能导入（10/31 登录）
  const [file, setFile] = useState<File | null>(null)
  const [preview, setPreview] = useState<FilePreview | null>(null)
  const [guess, setGuess] = useState<ColumnGuessResult | null>(null) // 列映射的猜测（#7 ①）
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [importing, setImporting] = useState(false)
  const [result, setResult] = useState<ImportResult | null>(null)
  const [activities, setActivities] = useState<Activity[]>([])
  const [files, setFiles] = useState<ImportedFile[]>([])
  const [deletingId, setDeletingId] = useState<number | null>(null)
  const [deleted, setDeleted] = useState<string | null>(null)
  const [categories, setCategories] = useState<string[]>([])
  const [ghgScopes, setGhgScopes] = useState<{ code: string; label: string }[]>([])
  const [mappings, setMappings] = useState<Mapping[]>([])
  // 下面卡片显示什么：活动表 / Process map / 文件；第一次读到活动时决定（有活动 → 表，没有 → 文件）
  const [tab, setTab] = useState<'activities' | 'map' | 'checks' | 'files'>('files')
  // 自动发现的数据问题（FR-16）：读不到（旧后端）就不显示 Data checks
  const [checks, setChecks] = useState<DataChecks | null>(null)
  // 第 6 项：正在看推算过程的活动（右侧抽屉）
  const [derivationOf, setDerivationOf] = useState<Activity | null>(null)
  const tabChosen = useRef(false)
  // 活动清单的筛选：搜索名字、阶段、只看要处理的
  const [search, setSearch] = useState('')
  const [stageFilter, setStageFilter] = useState<string | null>(null)
  const [show, setShow] = useState<'all' | 'attention'>('all')
  const datapointId = datapoint?.id

  // 类别清单（下拉框选项）：选了 datapoint 才需要，只读一次
  const needCategories = datapointId !== undefined
  useEffect(() => {
    if (!needCategories) return
    listCategories()
      .then(setCategories)
      .catch(() => {}) // 读不到就不显示 Category 列，不影响别的
    listGhgScopes()
      .then(setGhgScopes)
      .catch(() => {}) // 读不到：GHG scope 只显示、不能改
  }, [needCategories])

  // GHG scope（FR-35）：研究员改一条；保存后用接口返回的活动替换（带新的 scope 和理由）
  async function changeGhgScope(a: Activity, code: string | null) {
    try {
      const updated = await setGhgScope(a.id, code)
      setActivities((list) => list.map((x) => (x.id === a.id ? updated : x)))
      toast.success(`Saved: ${a.name} → ${updated.ghg_scope?.label ?? 'no GHG scope'}`, 2)
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : 'Could not save the GHG scope.', 4)
    }
  }

  // 页面顶部的轻提示（几秒后自己消失），用来告诉研究员改动已经保存
  const [toast, toastHolder] = message.useMessage()
  // 12/16（方案 C）：分类的运行状态只在这里保留一份，列标题里放无状态的 RunMenu；选了菜单项先确认再运行
  const classifyRun = useAgentRun('classify', datapoint?.id ?? null, () => {
    if (!datapoint) return
    reload(datapoint.id)
    onImported?.()
  })
  const [modal, modalHolder] = Modal.useModal()

  // 研究员手动改类别：先改界面，保存成功给提示；失败给错误提示并重新读一次，回到真实状态
  async function changeCategory(a: Activity, category: string | null) {
    if (datapointId === undefined) return
    setActivities((list) => list.map((x) => (x.id === a.id ? { ...x, category } : x)))
    try {
      const saved = await setCategory(a.id, category)
      // GHG scope 按类别现算（FR-35）：用接口返回的新 scope
      setActivities((list) => list.map((x) => (x.id === a.id ? { ...x, ghg_scope: saved.ghg_scope } : x)))
      toast.success(`Saved: ${a.name} → ${category ?? 'no category'}`, 2)
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : 'Could not save the category.', 4)
      await reload(datapointId)
    }
  }

  // 因子匹配的结果（#8）单独读：读不到（比如还没匹配过）不影响活动清单
  const loadChecks = (id: number) =>
    getDataChecks(id)
      .then(setChecks)
      .catch(() => setChecks(null))

  const loadMappings = (id: number) =>
    listMappings(id)
      .then(setMappings)
      .catch(() => setMappings([]))

  useEffect(() => {
    if (datapointId !== undefined) {
      loadMappings(datapointId)
      loadChecks(datapointId)
    }
  }, [datapointId])

  // 打开页面 / 换 datapoint 时，读出已经导入的文件和活动
  useEffect(() => {
    if (datapointId === undefined) return
    let active = true
    Promise.all([listImportedFiles(datapointId), listActivities(datapointId)])
      .then(([f, a]) => {
        if (!active) return
        setFiles(f)
        setActivities(a)
        if (!tabChosen.current) {
          tabChosen.current = true
          setTab(a.length > 0 ? 'activities' : 'files')
        }
      })
      .catch((e) => active && setError(e instanceof ApiError ? e.message : 'Could not load activities.'))
    return () => {
      active = false
    }
  }, [datapointId])

  async function reload(id: number) {
    const [f, a] = await Promise.all([listImportedFiles(id), listActivities(id)])
    setFiles(f)
    setActivities(a)
    await Promise.all([loadMappings(id), loadChecks(id)])
  }

  async function removeImport(f: ImportedFile) {
    if (datapointId === undefined) return
    setDeletingId(f.id)
    setError(null)
    setDeleted(null)
    try {
      const r = await deleteImport(datapointId, f.id)
      setDeleted(`Deleted the import of ${f.filename} (${r.activities_deleted} activities).`)
      setResult(null) // 上面的导入摘要可能就是这个文件的，删了就不再显示
      await reload(datapointId)
      onImported?.()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not delete the import.')
    } finally {
      setDeletingId(null)
    }
  }

  async function runImport(mapping?: ColumnMapping) {
    if (!file || datapointId === undefined) return
    setImporting(true)
    setError(null)
    setResult(null)
    try {
      setResult(await importMatrix(datapointId, file, preview?.sheet, mapping))
      setDeleted(null)
      await reload(datapointId)
      // 导入完成：文件预览和导入按钮收起（不再能重复导入），直接去看导入的活动；摘要显示在活动表上方
      setFile(null)
      setPreview(null)
      setGuess(null)
      setTab('activities')
      onImported?.()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Import failed.')
    } finally {
      setImporting(false)
    }
  }

  async function load(f: File, sheet?: string) {
    setLoading(true)
    setError(null)
    setGuess(null)
    try {
      const p = await previewFile(f, sheet)
      setPreview(p)
      loadGuess(f, p.sheet)
    } catch (e) {
      setPreview(null)
      setError(e instanceof ApiError ? e.message : 'Something went wrong.')
    } finally {
      setLoading(false)
    }
  }

  // 认不认得这张表（#7 ①）：专家版式 → 直接导入；否则给出列映射让研究员确认。
  // 读不到（如旧后端）就当作认得，保持原来的导入按钮
  async function loadGuess(f: File, sheet?: string, headerRow?: number) {
    try {
      const g = await guessColumns(f, sheet, headerRow)
      setGuess(g && 'layout' in g ? g : null)
    } catch (e) {
      setGuess(null)
      if (e instanceof ApiError && e.code === 'choose_sheet') setError(e.message)
    }
  }

  // 认不出版式（列映射有结果、layout 为空）→ 显示列映射卡片，不显示普通导入按钮
  const needsMapping = guess !== null && guess.layout === null

  const byActivity = useMemo(() => new Map(mappings.map((m) => [m.activity_id, m])), [mappings])
  const unclassified = activities.filter((a) => a.category === null).length
  // 每条活动还没处理的数据问题（FR-16）
  const openIssues = useMemo(() => {
    const out = new Map<number, DataIssue[]>()
    for (const i of checks?.issues ?? []) if (!i.dismissed) out.set(i.activity_id, [...(out.get(i.activity_id) ?? []), i])
    return out
  }, [checks])
  // 计算表导入的文件：数量旁边有 ƒx（第 6 项）
  const derivedFiles = useMemo(() => new Set(files.filter((f) => f.layout === 'calculation_sheet').map((f) => f.id)), [files])
  // 有过问题（没处理的或确认过的）才显示 Data checks 视图；一条都没有就不占位置
  const showChecks = checks !== null && checks.open + checks.dismissed > 0
  const attention = activities.filter((a) => needsAttention(a, byActivity.get(a.id), openIssues)).length
  const stages = [...new Set(activities.map((a) => a.stage).filter((x): x is string => x !== null))]
  const query = search.trim().toLowerCase()
  const shown = activities.filter(
    (a) =>
      (!query || a.name.toLowerCase().includes(query)) &&
      (stageFilter === null || a.stage === stageFilter) &&
      (show === 'all' || needsAttention(a, byActivity.get(a.id), openIssues)),
  )

  // Files：上传 → 原样预览 → 导入（专家版式直接导入，认不出的表先确认列）→ 导入过的文件
  const filesPane = (
    <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
      {!canEdit && <Alert type="info" showIcon title={REVIEWER_CANNOT} />}
      <Upload.Dragger
        disabled={!canEdit}
        accept=".xlsx,.csv,.docx"
        showUploadList={false}
        // 返回 false：不让 antd 自己上传，我们用 previewFile 自己发请求
        beforeUpload={(f) => {
          tabChosen.current = true // 已经在 Files 里选了文件：活动读出来后不要自动跳走
          setFile(f)
          setResult(null)
          load(f)
          return false
        }}
      >
        <div style={{ color: C.leaf, display: 'flex', justifyContent: 'center', marginBottom: 8 }}>
          <Icon name="upload" size={24} />
        </div>
        <Typography.Paragraph style={{ margin: 0, fontWeight: 500 }}>
          Drop an activity file here, or click to choose one
        </Typography.Paragraph>
        <Typography.Text type="secondary">Excel (.xlsx), CSV or a Word LCA report (.docx), up to 50 MB</Typography.Text>
      </Upload.Dragger>

      {error && <Alert type="error" showIcon title={error} />}

      {loading && <Spin description="Reading file…" />}

      {preview && file && !loading && (
        <>
          <Space wrap>
            <Typography.Text strong>{preview.filename}</Typography.Text>
            {preview.file_type === 'xlsx' && (
              <Select
                aria-label="Sheet"
                style={{ minWidth: 220 }}
                value={preview.sheet}
                options={preview.sheets.map((s) => ({ value: s, label: s }))}
                onChange={(s) => load(file, s)}
              />
            )}
            {preview.file_type === 'xlsx' && !needsMapping && (
              <Button type="primary" loading={importing} onClick={() => runImport()}>
                Import activities{datapoint ? ` into ${datapoint.name}` : ''}
              </Button>
            )}
          </Space>
          {needsMapping && guess && (
            <ColumnMappingCard
              key={`${guess.sheet}-${guess.header_row}`}
              guess={guess}
              sample={firstValues(preview, guess.header_row)}
              datapointName={datapoint?.name}
              importing={importing}
              onHeaderRowChange={(row) => loadGuess(file, preview.sheet, row)}
              onImport={(mapping) => runImport(mapping)}
            />
          )}
          {(preview.truncated_rows || preview.truncated_cols) && (
            <Typography.Text type="secondary">
              Showing the first {preview.rows.length} rows
              {preview.truncated_cols ? ` and ${preview.n_cols} columns` : ''} of this sheet.
            </Typography.Text>
          )}
          <Table<PreviewRow>
            size="small"
            bordered
            rowKey="row_number"
            columns={buildColumns(preview.n_cols)}
            dataSource={preview.rows}
            pagination={false}
            // fixed：严格按每列设定的宽度显示（否则第一列会被撑得很宽）
            tableLayout="fixed"
            scroll={{ x: 56 + 140 * preview.n_cols, y: 480 }}
          />
        </>
      )}

      {deleted && <Alert type="success" showIcon closable title={deleted} />}

      {datapoint && files.length > 0 && (
        <>
          <Typography.Title level={5} style={{ margin: '8px 0 0' }}>
            Imported files ({files.length})
          </Typography.Title>
          <ImportedFiles files={files} deletingId={deletingId} onDelete={removeImport} />
        </>
      )}
    </Space>
  )

  const header = (
    <PageHeader
      title="Inventory"
      // 12/21 用户：新用户不知道 Category 旁的 ✦ 能重新分类，副标题里点明（图标和表头上的一样）
      subtitle={
        <>
          Activities by hotspot category. Press{' '}
          <span style={{ display: 'inline-block', verticalAlign: '-2px', color: C.leaf }}><Icon name="sparkle" size={14} /></span> to classify{classifyRun.run !== null ? ' again' : ' them'}.
        </>
      }
      actions={
        <>
          {/* 12/16 用户：Import file 打开的就是文件列表，下面不用再放 Files 按钮；审核人不能导入，给他一个只看文件的 Files */}
          {datapoint &&
            (canEdit ? (
              <Button icon={<Icon name="upload" size={17} />} onClick={() => setTab('files')}>
                Import file
              </Button>
            ) : (
              <Button onClick={() => setTab('files')}>Files</Button>
            ))}
          <ContinueButton label="Continue to Match & review" onClick={() => go?.('review')} disabled={!datapoint} />
        </>
      }
    />
  )

  // 没选 datapoint：和其他页一样提示先选研究（10/26 修：以前还显示拖放区和导入按钮，但导入不了）
  if (!datapoint) {
    return (
      <div>
        {header}
        <NoStudy />
      </div>
    )
  }

  const n = activities.length
  const finished = () => {
    reload(datapoint.id)
    onImported?.()
  }
  const activitiesPane =
    n === 0 ? (
      <Empty style={{ margin: '24px 0' }} description="No activities yet.">
        <Button type="primary" onClick={() => setTab('files')}>
          Add a file
        </Button>
      </Empty>
    ) : (
      <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
        {checks !== null && checks.open > 0 && (
          <CalmNote>
            <Space wrap size={12}>
              <span>
                {checks.open} possible data problem{checks.open === 1 ? '' : 's'} found in the imported data.
              </span>
              <ArrowLink onClick={() => setTab('checks')}>Review data checks</ArrowLink>
            </Space>
          </CalmNote>
        )}
        {/* 12/16 用户：要告诉用户分类按钮在哪——还有没分类的活动时提示一句（审核人不能运行，不提示） */}
        {canEdit && unclassified > 0 && (
          <CalmNote>
            {unclassified === n
              ? `The activities have no hotspot category yet. Press Classify next to the Category heading in the table to let the agent assign them.`
              : `${unclassified} ${unclassified === 1 ? 'activity has' : 'activities have'} no hotspot category yet. Press Classify next to the Category heading in the table, or choose a category in the row.`}
          </CalmNote>
        )}
        <Space wrap>
          <Input
            allowClear
            aria-label="Search activities"
            placeholder="Search activities"
            prefix={
              <span style={{ color: C.muted, display: 'flex' }}>
                <Icon name="search" size={17} />
              </span>
            }
            style={{ width: 300 }}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <Select
            aria-label="Stage"
            style={{ minWidth: 150 }}
            value={stageFilter ?? ''}
            popupMatchSelectWidth={false}
            options={[{ value: '', label: 'All stages' }, ...stages.map((st) => ({ value: st, label: st }))]}
            onChange={(v: string) => setStageFilter(v === '' ? null : v)}
          />
          <Select
            aria-label="Show"
            style={{ minWidth: 190 }}
            value={show}
            popupMatchSelectWidth={false}
            options={[
              { value: 'all', label: `All activities · ${n}` },
              { value: 'attention', label: `Needs attention · ${attention}` },
            ]}
            onChange={(v) => setShow(v)}
          />
          {shown.length !== n && (
            <Typography.Text type="secondary">
              Showing {shown.length} of {n}
            </Typography.Text>
          )}
        </Space>
        <ActivityTable
          activities={shown}
          categories={categories.length > 0 ? categories : undefined}
          mappings={mappings}
          issues={openIssues}
          derivedFiles={derivedFiles}
          onShowDerivation={setDerivationOf}
          onCategoryChange={changeCategory}
          ghgScopes={ghgScopes.length > 0 ? ghgScopes : undefined}
          onGhgScopeChange={changeGhgScope}
          categoryAction={
            // 12/16 用户（方案 C）：分类放在 Category 列标题上（页头下面不再单独放）
            <RunMenu
              kind="classify"
              state={classifyRun}
              missing={unclassified}
              disabled={n === 0}
              status={`${n - unclassified}/${n}`}
              onPick={(scope) => {
                const t = runConfirmText('classify', scope, classifyRun.run !== null, n, unclassified)
                void modal.confirm({ ...t, cancelText: 'Cancel', onOk: () => classifyRun.start(scope) })
              }}
            />
          }
        />
      </Space>
    )

  return (
    <div>
      {toastHolder}
      {modalHolder}
      {derivationOf && (
        <DerivationDrawer key={derivationOf.id} activity={derivationOf} onClose={() => setDerivationOf(null)} onChanged={finished} />
      )}
      {header}

      {tab === 'files' ? (
        <Card
          title={`Files (${files.length})`}
          extra={
            n > 0 ? (
              <Button icon={<Icon name="back" size={16} />} onClick={() => setTab('activities')}>
                Back to activities
              </Button>
            ) : undefined
          }
        >
          {filesPane}
        </Card>
      ) : (
        <Card
          title="Activities"
          extra={
            <Segmented
              aria-label="View"
              value={tab}
              onChange={(v) => setTab(v as 'activities' | 'map' | 'checks')}
              options={[
                { value: 'activities', label: 'Table' },
                { value: 'map', label: 'Process map', disabled: n === 0 },
                ...(showChecks ? [{ value: 'checks', label: `Data checks · ${checks.open}` }] : []),
              ]}
            />
          }
        >
          {result && (
            <div style={{ marginBottom: 16 }}>
              <ImportSummary result={result} onClose={() => setResult(null)} />
            </div>
          )}
          {tab === 'map' ? (
            <ProcessMapView datapointId={datapoint.id} />
          ) : tab === 'checks' && showChecks ? (
            <DataChecksPanel checks={checks} onChanged={setChecks} />
          ) : (
            activitiesPane
          )}
        </Card>
      )}
    </div>
  )
}

// 表头下面第一行数据的值（列号 → 文字），帮研究员认列
function firstValues(preview: FilePreview, headerRow: number | null): Record<number, string> {
  const row = preview.rows.find((r) => r.row_number === (headerRow ?? 0) + 1)
  if (!row) return {}
  return Object.fromEntries(
    row.cells.map((v, i) => [i, v === null ? '' : formatCell(v)] as [number, string]),
  )
}

