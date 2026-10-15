import { useState } from 'react'
import { Alert, Select, Space, Spin, Table, Typography, Upload } from 'antd'
import type { TableColumnsType } from 'antd'
import { ApiError, previewFile, type FilePreview, type PreviewRow } from './api'
import { columnLetter, formatCell } from './format'

// 第 1 步“上传与预览”（Detailed Design 第 4 节 Page 1；#6 只做原样预览，
// 找表头、给列定含义在 #7）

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

export default function UploadPage() {
  // 页面上会变的东西都放在 state 里：选中的文件、预览结果、是否在加载、错误信息
  const [file, setFile] = useState<File | null>(null)
  const [preview, setPreview] = useState<FilePreview | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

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
          </Space>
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
    </Space>
  )
}
