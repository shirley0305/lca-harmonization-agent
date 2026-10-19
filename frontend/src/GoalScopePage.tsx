import { useEffect, useState } from 'react'
import { Alert, Button, Form, Input, InputNumber, Select, Space, Spin, Typography } from 'antd'
import {
  ApiError,
  type GoalScope,
  getGoalScope,
  listImpactCategories,
  saveGoalScope,
  type GoalScopeInput,
  type ImpactCategory,
} from './api'

// LCA 第 ① 步 Goal & Scope（M0，FR-25）：研究目的、功能单位和参考流、系统边界（阶段）、
// 截断规则、时间 / 地域、要报告的影响指标。功能单位、参考流、指标必填——
// 没有它们后面算不出“每功能单位”的结果（ADVISE 没设功能单位就没有结果，见 Project 文档 02）。
// 阶段可以先空着：第 ② 步导入 Matrix 时自动采用文件里的阶段，之后回到这里可以改（10/19）。
// 导入过带 Conversion 列的 Matrix 时，参考流数量下面提示文件里的换算系数，一键填入。

// 还没选过指标时的默认值：GWP100（专家口径）+ CED + 用水（见 00“功能范围”M4）
const DEFAULT_CATEGORIES = ['gwp100', 'ced_total', 'recipe_h_water_use']

// 表单里的值：阶段在表单里是 [{name}] 列表（方便增删），保存时再变回 string[]
interface FormValues extends Omit<GoalScopeInput, 'stages'> {
  stages: { name: string }[]
}

interface Props {
  datapointId: number
  onSaved?: () => void // 保存成功后通知 App（刷新顶栏的“已设置”状态）
}

export default function GoalScopePage({ datapointId, onSaved }: Props) {
  const [form] = Form.useForm<FormValues>()
  const [categories, setCategories] = useState<ImpactCategory[]>([])
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [savedAt, setSavedAt] = useState<string | null>(null)
  const [fileRef, setFileRef] = useState<GoalScope['file_reference']>(null)

  // 读指标列表和这个 datapoint 已保存的内容，填进表单
  useEffect(() => {
    let active = true // 切换 datapoint 时，丢掉上一个还没回来的结果
    Promise.all([listImpactCategories(), getGoalScope(datapointId)])
      .then(([cats, gs]) => {
        if (!active) return
        setCategories(cats)
        setFileRef(gs.file_reference)
        const available = new Set(cats.map((c) => c.code))
        form.setFieldsValue({
          goal: gs.goal,
          functional_unit: gs.functional_unit ?? '',
          reference_amount: gs.reference_amount ?? undefined,
          reference_unit: gs.reference_unit ?? '',
          stages: gs.stages.map((name) => ({ name })),
          cut_off_rule: gs.cut_off_rule,
          time_period: gs.time_period,
          geography: gs.geography,
          impact_categories:
            gs.impact_categories.length > 0
              ? gs.impact_categories
              : DEFAULT_CATEGORIES.filter((c) => available.has(c)),
        } as Partial<FormValues>)
      })
      .catch((e) => active && setError(e instanceof ApiError ? e.message : 'Could not load.'))
      .finally(() => active && setLoading(false))
    return () => {
      active = false
    }
  }, [datapointId, form])

  async function save(values: FormValues) {
    setSaving(true)
    setError(null)
    setSavedAt(null)
    try {
      await saveGoalScope(datapointId, {
        ...values,
        stages: values.stages.map((s) => s.name),
        goal: values.goal ?? null,
        cut_off_rule: values.cut_off_rule ?? null,
        time_period: values.time_period ?? null,
        geography: values.geography ?? null,
      })
      setSavedAt(new Date().toLocaleTimeString())
      onSaved?.()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not save.')
    } finally {
      setSaving(false)
    }
  }

  if (loading) return <Spin description="Loading…" style={{ marginTop: 24 }} />

  const required = (label: string) => [{ required: true, whitespace: true, message: `${label} is required` }]

  return (
    <Form<FormValues>
      form={form}
      layout="vertical"
      onFinish={save}
      style={{ marginTop: 24, maxWidth: 760 }}
      requiredMark="optional"
    >
      <Typography.Title level={5} style={{ marginTop: 0 }}>
        Goal
      </Typography.Title>
      <Form.Item label="Goal of the study" name="goal">
        <Input.TextArea rows={2} placeholder="e.g. Carbon footprint of a security service contract" />
      </Form.Item>

      <Typography.Title level={5}>Functional unit and reference flow</Typography.Title>
      <Form.Item label="Functional unit" name="functional_unit" rules={required('Functional unit')}>
        <Input placeholder="e.g. 1 m2 of site secured for one man-day" />
      </Form.Item>
      <Space align="start" wrap>
        <Form.Item
          label="Reference flow amount"
          name="reference_amount"
          rules={[
            { required: true, message: 'Reference flow amount is required' },
            { type: 'number', min: Number.MIN_VALUE, message: 'Must be greater than 0' },
          ]}
        >
          <InputNumber style={{ width: 220 }} placeholder="e.g. 1000000" />
        </Form.Item>
        <Form.Item label="Unit" name="reference_unit" rules={required('Unit')}>
          <Input style={{ width: 200 }} placeholder="e.g. m2*man-day" />
        </Form.Item>
      </Space>
      {fileRef && (
        <Typography.Paragraph type="secondary" style={{ marginTop: -8 }}>
          {fileRef.filename}: one {fileRef.flow_name ?? 'reference flow'} ={' '}
          {fileRef.conversion_factor.toLocaleString('en')} functional units.{' '}
          <Button
            size="small"
            onClick={() => form.setFieldValue('reference_amount', fileRef.conversion_factor)}
          >
            Use this amount
          </Button>
        </Typography.Paragraph>
      )}

      <Typography.Title level={5}>System boundary</Typography.Title>
      <Typography.Paragraph type="secondary">
        Life cycle stages in order. Leave this empty if you will import a Matrix in the next step: its
        stages are used, and you can edit them here afterwards.
      </Typography.Paragraph>
      <Form.List name="stages">
        {(fields, { add, remove, move }, { errors }) => (
          <>
            {fields.map((field, index) => (
              <Space key={field.key} align="baseline" style={{ display: 'flex' }}>
                <Typography.Text type="secondary" style={{ width: 20 }}>
                  {index + 1}
                </Typography.Text>
                <Form.Item
                  name={[field.name, 'name']}
                  rules={required('Stage name')}
                  style={{ marginBottom: 8 }}
                >
                  <Input aria-label={`Stage ${index + 1}`} style={{ width: 320 }} placeholder="Stage name" />
                </Form.Item>
                <Button size="small" disabled={index === 0} onClick={() => move(index, index - 1)}>
                  Up
                </Button>
                <Button
                  size="small"
                  disabled={index === fields.length - 1}
                  onClick={() => move(index, index + 1)}
                >
                  Down
                </Button>
                <Button size="small" onClick={() => remove(field.name)}>
                  Remove
                </Button>
              </Space>
            ))}
            <Button onClick={() => add({ name: '' })} style={{ marginTop: 4 }}>
              Add stage
            </Button>
            <Form.ErrorList errors={errors} />
          </>
        )}
      </Form.List>
      <Form.Item label="Cut-off rule" name="cut_off_rule" style={{ marginTop: 16 }}>
        <Input placeholder="e.g. Flows below 1% of total mass are excluded" />
      </Form.Item>

      <Typography.Title level={5}>Time and geography</Typography.Title>
      <Space align="start" wrap>
        <Form.Item label="Time period" name="time_period">
          <Input style={{ width: 240 }} placeholder="e.g. 2025-01 to 2025-12" />
        </Form.Item>
        <Form.Item label="Geography" name="geography">
          <Input style={{ width: 240 }} placeholder="e.g. Singapore" />
        </Form.Item>
      </Space>

      <Typography.Title level={5}>Impact categories</Typography.Title>
      <Form.Item
        label="Impact categories to report"
        name="impact_categories"
        rules={[{ required: true, type: 'array', min: 1, message: 'Choose at least one impact category' }]}
      >
        <Select
          mode="multiple"
          aria-label="Impact categories"
          options={categories.map((c) => ({
            value: c.code,
            label: `${c.name} (${c.unit})`,
          }))}
          optionFilterProp="label"
        />
      </Form.Item>

      {error && <Alert type="error" showIcon title={error} style={{ marginBottom: 16 }} />}
      {savedAt && (
        <Alert type="success" showIcon title={`Saved at ${savedAt}`} style={{ marginBottom: 16 }} />
      )}
      <Button type="primary" htmlType="submit" loading={saving}>
        Save goal and scope
      </Button>
    </Form>
  )
}
