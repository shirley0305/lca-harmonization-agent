import { useEffect, useState } from 'react'
import { Alert, Button, Select, Space, Spin, Table, Tabs, Tooltip, Typography, Upload } from 'antd'
import type { TableColumnsType } from 'antd'
import {
  ApiError,
  importMatrix,
  listActivities,
  previewFile,
  type Activity,
  type Datapoint,
  type FilePreview,
  type ImportResult,
  type PreviewRow,
} from './api'
import ActivityTable from './ActivityTable'
import ProcessMapView from './ProcessMapView'
import { columnLetter, formatCell } from './format'

// 第 2 步“上传与导入”（Detailed Design 第 4 节 Page 1）：
// #6 原样预览 → #7 把 Matrix 导入到选中的 datapoint，下面显示活动清单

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
  datapoint?: Datapoint | null // 没选 datapoint 时只能预览，不能导入
  onImported?: () => void // 导入成功后通知 App（阶段可能被写进了 Goal & Scope）
}

function ImportSummary({ result }: { result: ImportResult }) {
  const ref = result.reference_flow
  const isList = result.layout === 'activity_list'
  return (
    <Alert
      type={result.warnings.length > 0 ? 'warning' : 'success'}
      showIcon
      title={
        isList
          ? `Imported ${result.activities} activities from '${result.sheet}'.`
          : `Imported ${result.activities} activities and ${result.links} stage links from '${result.sheet}'.`
      }
      description={
        <>
          {result.replaced && <div>Replaced the previous import of this file.</div>}
          {isList && (
            <div>Activity list layout: the file has no stage links or reference flow.</div>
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

export default function UploadPage({ datapoint, onImported }: Props) {
  // 页面上会变的东西都放在 state 里：选中的文件、预览结果、是否在加载、错误信息
  const [file, setFile] = useState<File | null>(null)
  const [preview, setPreview] = useState<FilePreview | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [importing, setImporting] = useState(false)
  const [result, setResult] = useState<ImportResult | null>(null)
  const [activities, setActivities] = useState<Activity[]>([])
  const datapointId = datapoint?.id

  // 打开页面 / 换 datapoint 时，读出已经导入的活动
  useEffect(() => {
    if (datapointId === undefined) return
    let active = true
    listActivities(datapointId)
      .then((a) => active && setActivities(a))
      .catch((e) => active && setError(e instanceof ApiError ? e.message : 'Could not load activities.'))
    return () => {
      active = false
    }
  }, [datapointId])

  async function runImport() {
    if (!file || datapointId === undefined) return
    setImporting(true)
    setError(null)
    setResult(null)
    try {
      setResult(await importMatrix(datapointId, file))
      setActivities(await listActivities(datapointId))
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
    try {
      setPreview(await previewFile(f, sheet))
    } catch (e) {
      setPreview(null)
      setError(e instanceof ApiError ? e.message : 'Something went wrong.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <Space orientation="vertical" size="middle" style={{ width: '100%', marginTop: 24 }}>
      <Upload.Dragger
        accept=".xlsx,.csv"
        showUploadList={false}
        // 返回 false：不让 antd 自己上传，我们用 previewFile 自己发请求
        beforeUpload={(f) => {
          setFile(f)
          setResult(null)
          load(f)
          return false
        }}
      >
        <Typography.Paragraph style={{ margin: 0 }}>
          Drop an activity file here, or click to choose one
        </Typography.Paragraph>
        <Typography.Text type="secondary">Excel (.xlsx) or CSV, up to 50 MB</Typography.Text>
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
            {preview.file_type === 'xlsx' && (
              <Tooltip
                title={datapoint ? undefined : 'Choose a datapoint above first'}
              >
                <Button
                  type="primary"
                  disabled={!datapoint}
                  loading={importing}
                  onClick={runImport}
                >
                  Import activities{datapoint ? ` into ${datapoint.name}` : ''}
                </Button>
              </Tooltip>
            )}
          </Space>
          {result && <ImportSummary result={result} />}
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

      {datapoint && activities.length > 0 && (
        <>
          <Typography.Title level={5} style={{ marginBottom: 0 }}>
            Activities in {datapoint.name} ({activities.length})
          </Typography.Title>
          <Tabs
            // destroyOnHidden：每次切到 Process map 都重新读一次（导入后会变）
            destroyOnHidden
            items={[
              { key: 'table', label: 'Table', children: <ActivityTable activities={activities} /> },
              { key: 'map', label: 'Process map', children: <ProcessMapView datapointId={datapoint.id} /> },
            ]}
          />
        </>
      )}
    </Space>
  )
}
