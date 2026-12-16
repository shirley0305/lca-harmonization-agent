import { useState } from 'react'
import { AutoComplete, Button, Form, InputNumber } from 'antd'
import { BASES, COMPANY_WIDE, shareText } from './format'
import { C, NUM } from './theme'

// 12/15 阶段分摊（Goal & Scope 每个阶段一行）：有的阶段记的是整个组织一段时间的总量（如全公司一年的用电），
// 只有一部分属于这份研究。填两个数——这份研究的量、整个组织的量（如合同人日、全公司年人日）——系统相除得出份额，
// 计算结果时这个阶段的每条 flow 乘上它。名字像“全公司 / 管理费用”的阶段还没设时，琥珀色提醒。
// 专业服务的专家 Matrix 导入时会自动读出这两个数（见 backend/app/inventory_import.py）。

export default function StageAllocationFields({ fieldName }: { fieldName: number }) {
  const form = Form.useFormInstance()
  const name = Form.useWatch(['stages', fieldName, 'name'], form) as string | undefined
  const amount = Form.useWatch(['stages', fieldName, 'amount'], form) as number | null | undefined
  const total = Form.useWatch(['stages', fieldName, 'total'], form) as number | null | undefined
  const share = shareText(amount, total)
  const [open, setOpen] = useState(false)
  const showing = open || amount != null || total != null
  const looksCompanyWide = !share && COMPANY_WIDE.test(name ?? '')

  if (!showing)
    return (
      <div style={{ paddingLeft: 30, fontSize: 12.5 }}>
        {looksCompanyWide && (
          <span style={{ color: C.amber, marginRight: 8 }}>
            Looks like company-wide totals: set an allocation so only this study's part is counted.
          </span>
        )}
        <Button size="small" type="link" style={{ padding: 0, height: 'auto', fontSize: 12.5 }} onClick={() => setOpen(true)}>
          {looksCompanyWide ? 'Set allocation' : 'Allocation'}
        </Button>
      </div>
    )

  const both = (other: 'amount' | 'total') => ({
    validator: (_: unknown, v: number | null | undefined) =>
      (v == null) === (form.getFieldValue(['stages', fieldName, other]) == null)
        ? Promise.resolve()
        : Promise.reject(new Error('Fill in both numbers, or neither')),
  })

  return (
    <div style={{ paddingLeft: 30, display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8, fontSize: 13, color: C.soft }}>
      <span>Allocation: this study</span>
      <Form.Item name={[fieldName, 'amount']} rules={[both('total')]} dependencies={[['stages', fieldName, 'total']]} style={{ marginBottom: 0 }}>
        <InputNumber size="small" min={0} aria-label={`Allocation amount for stage ${fieldName + 1}`} style={{ width: 110 }} />
      </Form.Item>
      <span>of</span>
      <Form.Item name={[fieldName, 'total']} rules={[both('amount')]} dependencies={[['stages', fieldName, 'amount']]} style={{ marginBottom: 0 }}>
        <InputNumber size="small" min={0} aria-label={`Allocation total for stage ${fieldName + 1}`} style={{ width: 120 }} />
      </Form.Item>
      <Form.Item name={[fieldName, 'basis']} style={{ marginBottom: 0 }}>
        <AutoComplete size="small" options={BASES} placeholder="man-days" aria-label={`Allocation basis for stage ${fieldName + 1}`} style={{ width: 150 }} />
      </Form.Item>
      {share && (
        <span style={{ ...NUM, color: C.leaf }} aria-label={`Allocation share for stage ${fieldName + 1}`}>
          = {share} counted
        </span>
      )}
      <Button
        size="small"
        type="text"
        style={{ color: C.muted }}
        onClick={() => {
          form.setFieldValue(['stages', fieldName, 'amount'], null)
          form.setFieldValue(['stages', fieldName, 'total'], null)
          form.setFieldValue(['stages', fieldName, 'basis'], null)
          setOpen(false)
        }}
      >
        No allocation
      </Button>
    </div>
  )
}
