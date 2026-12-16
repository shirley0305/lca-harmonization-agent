import { useState } from 'react'
import { Button, Drawer, Form, Input, InputNumber } from 'antd'
import type { Activity, ManualFactorInput } from './api'
import { formatAmount } from './format'
import { C } from './theme'

// FR-10：Agent 的 Top-3 都不对、因子库也搜不到时，研究员自己录入一个因子（11/18，照用户确认的效果图 B）。
// 只录 GWP100（专家报告的指标；SEFR / 文献因子也只有 GWP），其他指标把这条 flow 算作“没有覆盖”。
// 保存后后端把它存进因子库（来源 Researcher-entered，编号 M0001…），并选给这条活动。

interface Values {
  name: string
  unit: string
  geography?: string
  gwp100: number | null
  reference: string
}

// 12/15：Emission factors 页的 Add a factor 也用它（没有活动；标题、按钮文字不同）
export default function ManualFactorDrawer({
  activity,
  onClose,
  onSave,
  title = 'Enter a factor',
  saveLabel = 'Save and use',
}: {
  activity: Activity | undefined
  title?: string
  saveLabel?: string
  onClose: () => void
  onSave: (input: ManualFactorInput) => Promise<boolean> // 成功返回 true（抽屉关闭）
}) {
  const [form] = Form.useForm<Values>()
  const unit = Form.useWatch('unit', form)
  const [saving, setSaving] = useState(false)
  const activityUnit = activity?.std_unit ?? activity?.unit ?? 'unit'

  const submit = async (v: Values) => {
    setSaving(true)
    const ok = await onSave({
      name: v.name,
      unit: v.unit,
      geography: v.geography?.trim() || null,
      values: { gwp100: v.gwp100 as number },
      reference: v.reference,
    })
    setSaving(false)
    if (ok) onClose()
  }

  const amount = activity?.std_quantity ?? activity?.quantity
  return (
    <Drawer
      open
      onClose={onClose}
      size={520}
      title={
        <div>
          <div>{title}</div>
          <div style={{ fontSize: 13, fontWeight: 400, color: C.muted, marginTop: 4 }}>
            {[activity?.name, activity?.stage, amount != null ? `${formatAmount(amount)} ${activityUnit}` : null]
              .filter(Boolean)
              .join(' · ')}
          </div>
        </div>
      }
      footer={
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <Button onClick={onClose} disabled={saving}>
            Cancel
          </Button>
          <Button type="primary" loading={saving} onClick={() => form.submit()}>
            {saveLabel}
          </Button>
        </div>
      }
    >
      <Form<Values>
        form={form}
        layout="vertical"
        requiredMark={false}
        initialValues={{ name: activity?.name ?? '', unit: activityUnit, geography: '', gwp100: null, reference: '' }}
        onFinish={(v) => void submit(v)}
      >
        <Form.Item label="Factor name" name="name" rules={[{ required: true, whitespace: true, message: 'Enter a name.' }]}>
          <Input maxLength={300} />
        </Form.Item>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
          <Form.Item
            label="Per unit"
            name="unit"
            extra="Change it if the value is per another unit."
            rules={[{ required: true, whitespace: true, message: 'Enter the unit.' }]}
          >
            <Input maxLength={50} />
          </Form.Item>
          <Form.Item
            label={
              <span>
                Geography <span style={{ color: C.muted, fontWeight: 400 }}>(optional)</span>
              </span>
            }
            name="geography"
          >
            <Input maxLength={50} />
          </Form.Item>
        </div>
        <Form.Item label="GWP100" name="gwp100" rules={[{ required: true, message: 'Enter the value.' }]}>
          <InputNumber
            style={{ width: '100%' }}
            aria-label="GWP100"
            suffix={<span style={{ color: C.muted, fontSize: 13.5 }}>kg CO2-eq per {unit?.trim() || 'unit'}</span>}
          />
        </Form.Item>
        <Form.Item
          label="Source of the value"
          name="reference"
          extra="Where the number comes from: a report, a supplier, or how you worked it out. Shown in the export and the audit log."
          rules={[{ required: true, whitespace: true, message: 'Say where the value comes from.' }]}
        >
          <Input.TextArea rows={3} maxLength={1000} />
        </Form.Item>
      </Form>
      <div style={{ background: C.canvas, borderRadius: 10, padding: '10px 14px', color: C.soft, fontSize: 13.5, lineHeight: 1.5 }}>
        Saved to the factor library as <b style={{ fontWeight: 500 }}>Researcher-entered</b>, so you can use it for any activity.
        It can't be edited afterwards, because results and exports refer to it.
        Only GWP100 is entered: other impact categories count this flow as not covered.
      </div>
    </Drawer>
  )
}
