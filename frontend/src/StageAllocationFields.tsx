import { useState } from 'react'
import { AutoComplete, Button, Form, Input, InputNumber } from 'antd'
import { BASES, COMPANY_WIDE, shareText } from './format'
import { C, NUM } from './theme'

// 12/15 阶段分摊（Goal & Scope 每个阶段一行）：有的阶段记的是整个组织一段时间的总量（如全公司一年的用电），
// 只有一部分属于这份研究。填两个数——这份研究的量、整个组织的量（如合同人日、全公司年人日）——系统相除得出份额，
// 计算结果时这个阶段的每条 flow 乘上它。名字像“全公司 / 管理费用”的阶段还没设时，琥珀色提醒。
// 专业服务的专家 Matrix 导入时会自动读出这两个数（见 backend/app/inventory_import.py）。

// 12/21 用户：Bitwarden 把这几个框当成登录框，弹出 “Save to Bitwarden” → 告诉密码管理器跳过它们
// （Bitwarden 认 data-bwignore，1Password 认 data-1p-ignore，LastPass 认 data-lpignore）
const NOT_A_LOGIN = { 'data-bwignore': 'true', 'data-1p-ignore': 'true', 'data-lpignore': 'true', autoComplete: 'off' } as const

export default function StageAllocationFields({ fieldName }: { fieldName: number }) {
  const form = Form.useFormInstance()
  const name = Form.useWatch(['stages', fieldName, 'name'], form) as string | undefined
  // 12/21 修：amount / total 的输入框只在 showing 时才渲染（才注册），不加 preserve 时 useWatch 读不到初始值 →
  // 已经有分摊的阶段（如 A&G C1 的 Organization Level）显示成“没设”的提醒，再保存会把分摊丢掉
  const amount = Form.useWatch(['stages', fieldName, 'amount'], { form, preserve: true }) as number | null | undefined
  const total = Form.useWatch(['stages', fieldName, 'total'], { form, preserve: true }) as number | null | undefined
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
        <InputNumber {...NOT_A_LOGIN} size="small" min={0} aria-label={`Allocation amount for stage ${fieldName + 1}`} style={{ width: 110 }} />
      </Form.Item>
      <span>of</span>
      <Form.Item name={[fieldName, 'total']} rules={[both('amount')]} dependencies={[['stages', fieldName, 'amount']]} style={{ marginBottom: 0 }}>
        <InputNumber {...NOT_A_LOGIN} size="small" min={0} aria-label={`Allocation total for stage ${fieldName + 1}`} style={{ width: 120 }} />
      </Form.Item>
      <Form.Item name={[fieldName, 'basis']} style={{ marginBottom: 0 }}>
        <AutoComplete options={BASES} style={{ width: 150 }}>
          {/* 标记要加在真正的输入框上（加在 AutoComplete 上只到外层容器，Bitwarden 照样弹） */}
          <Input {...NOT_A_LOGIN} size="small" placeholder="man-days" aria-label={`Allocation basis for stage ${fieldName + 1}`} />
        </AutoComplete>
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
