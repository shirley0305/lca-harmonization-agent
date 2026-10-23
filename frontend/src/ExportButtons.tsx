import { useState } from 'react'
import { Button, Dropdown, Modal, message } from 'antd'
import { ApiError, UnreviewedRowsError, downloadExport, type ExportFormat } from './api'
import Icon from './Icon'

// 导出（M5，#12）：Excel（Summary / Activity Table / LCIA / Audit Log / Change History）或同内容的 JSON。
// 还有没审核的行：先说有几条、问是否仍要导出；确认后导出，那些行在文件里标 NOT REVIEWED。

function save(blob: Blob, filename: string) {
  // 浏览器下载文件的常用做法：给数据做一个临时网址，用一个看不见的链接“点”一下
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

export default function ExportButtons({ datapointId }: { datapointId: number }) {
  const [busy, setBusy] = useState<ExportFormat | null>(null)
  const [modal, modalHolder] = Modal.useModal()
  const [toast, toastHolder] = message.useMessage()

  async function run(format: ExportFormat, allowOpen = false) {
    setBusy(format)
    try {
      const { blob, filename } = await downloadExport(datapointId, format, allowOpen)
      save(blob, filename)
      toast.success(`Exported ${filename}`)
    } catch (e) {
      if (e instanceof UnreviewedRowsError) {
        modal.confirm({
          title: `${e.unreviewed} flows are not reviewed yet`,
          content: 'Export anyway? They will be flagged as NOT REVIEWED in the file, and the results are incomplete.',
          okText: 'Export anyway',
          cancelText: 'Cancel',
          onOk: () => run(format, true),
        })
      } else {
        toast.error(e instanceof ApiError ? e.message : 'Export failed.')
      }
    } finally {
      setBusy(null)
    }
  }

  // 一个 “Export” 按钮，点开选格式（10/23 照效果图：页头右上角只放一个按钮）
  return (
    <>
      {modalHolder}
      {toastHolder}
      <Dropdown
        trigger={['click']}
        placement="bottomRight"
        menu={{
          items: [
            { key: 'xlsx', label: 'Excel' },
            { key: 'json', label: 'JSON' },
          ],
          onClick: ({ key }) => run(key as ExportFormat),
        }}
      >
        <Button icon={<Icon name="upload" size={17} />} loading={busy !== null}>
          Export
        </Button>
      </Dropdown>
    </>
  )
}
