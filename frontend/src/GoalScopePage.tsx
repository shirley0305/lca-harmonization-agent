import { useEffect, useState } from 'react'
import { Alert, Button, Form, Input, InputNumber, Select, Spin } from 'antd'
import Status from './Status'
import { C, FONT_DISPLAY, NUM } from './theme'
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
      style={{ maxWidth: 1040 }}
      requiredMark="optional"
    >
      {/* 10/23 页面优化：左右两栏——左边一节讲什么（为什么要填、影响哪一步），右边是要填的字段；节与节之间用分隔线 */}
      <Section
        first
        title="Goal"
        text="The first of the four ISO 14040/44 steps. Everything that follows (inventory, impacts, interpretation) is read against what you set here, and you can come back to change it."
      >
        <Form.Item
          label="Goal of the study"
          name="goal"
          extra="Why the study is done and who will use the results."
        >
          <Input.TextArea rows={2} placeholder="e.g. Find the hotspots of a security service contract for the client" />
        </Form.Item>
      </Section>

      <Section
        title="Functional unit"
        text="The amount of service every result refers to, so contracts of different sizes can be compared. Results per functional unit are the total divided by the reference flow amount."
      >
        <Form.Item label="Functional unit" name="functional_unit" rules={required('Functional unit')}>
          <Input placeholder="e.g. 1 m2 of site secured for one man-day" />
        </Form.Item>
        <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 1fr)', gap: 16 }}>
          <Form.Item
            label="Reference flow amount"
            name="reference_amount"
            rules={[
              { required: true, message: 'Reference flow amount is required' },
              { type: 'number', min: Number.MIN_VALUE, message: 'Must be greater than 0' },
            ]}
            extra="How many functional units the imported data covers, e.g. 1,000,000 for a contract of 1,000,000 m2 × man-days."
          >
            <InputNumber style={{ width: '100%' }} placeholder="e.g. 1000000" />
          </Form.Item>
          <Form.Item label="Unit" name="reference_unit" rules={required('Unit')}>
            <Input placeholder="e.g. m2*man-day" />
          </Form.Item>
        </div>
        {fileRef && (
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 16,
              padding: '10px 14px',
              background: C.canvas,
              borderLeft: `3px solid ${C.leaf}`,
              fontSize: 13,
              color: C.soft,
              marginBottom: 8,
            }}
          >
            <span style={NUM}>
              {fileRef.filename}: one {fileRef.flow_name ?? 'reference flow'} ={' '}
              {fileRef.conversion_factor.toLocaleString('en')} functional units.
            </span>
            <Button size="small" onClick={() => form.setFieldValue('reference_amount', fileRef.conversion_factor)}>
              Use this amount
            </Button>
          </div>
        )}
      </Section>

      <Section
        title="System boundary"
        text="The life cycle stages included, in order. Activities are grouped by stage and the hotspot table has one column per stage. If you import a Matrix next, its stages are used and can be edited here afterwards."
      >
        <Form.List name="stages">
          {(fields, { add, remove, move }, { errors }) => (
            <>
              {fields.length > 0 && (
                <div style={{ borderTop: `1px solid ${C.lineSoft}`, marginBottom: 12 }}>
                  {fields.map((field, index) => (
                    <div
                      key={field.key}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: 12,
                        padding: '8px 0',
                        borderBottom: `1px solid ${C.lineSoft}`,
                      }}
                    >
                      <span style={{ ...NUM, width: 18, color: C.muted, fontSize: 13 }}>{index + 1}</span>
                      <Form.Item name={[field.name, 'name']} rules={required('Stage name')} style={{ marginBottom: 0, flex: 1 }}>
                        <Input aria-label={`Stage ${index + 1}`} variant="borderless" placeholder="Stage name" style={{ paddingInline: 0 }} />
                      </Form.Item>
                      <Button size="small" type="text" disabled={index === 0} onClick={() => move(index, index - 1)}>
                        Up
                      </Button>
                      <Button
                        size="small"
                        type="text"
                        disabled={index === fields.length - 1}
                        onClick={() => move(index, index + 1)}
                      >
                        Down
                      </Button>
                      <Button size="small" type="text" onClick={() => remove(field.name)} style={{ color: C.muted }}>
                        Remove
                      </Button>
                    </div>
                  ))}
                </div>
              )}
              <Button onClick={() => add({ name: '' })}>Add stage</Button>
              <Form.ErrorList errors={errors} />
            </>
          )}
        </Form.List>
        <Form.Item
          label="Cut-off rule"
          name="cut_off_rule"
          style={{ marginTop: 24 }}
          extra="Which small flows may be left out and why, so readers know what the total does not include."
        >
          <Input placeholder="e.g. Flows below 1% of total mass are excluded" />
        </Form.Item>
      </Section>

      <Section
        title="Time and geography"
        text="When and where the activities took place. Emission factors depend on both, for example a country's electricity grid in a given year, so the agent and the reviewer use them to judge which factor fits."
      >
        <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 1fr)', gap: 16 }}>
          <Form.Item label="Time period" name="time_period">
            <Input placeholder="e.g. 2025-01 to 2025-12" />
          </Form.Item>
          <Form.Item label="Geography" name="geography">
            <Input placeholder="e.g. Singapore" />
          </Form.Item>
        </div>
      </Section>

      <Section
        title="Impact categories"
        text="The environmental effects to calculate. Singapore (SEFR) and literature factors give GWP100 only, so other categories may cover fewer flows."
      >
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
      </Section>

      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 16,
          paddingTop: 24,
          borderTop: `1px solid ${C.line}`,
          marginLeft: SECTION_LEFT,
        }}
      >
        <Button type="primary" htmlType="submit" loading={saving}>
          Save goal and scope
        </Button>
        {savedAt && <Status tone="done">Saved at {savedAt}</Status>}
      </div>
      {error && <Alert type="error" showIcon title={error} style={{ marginTop: 16, marginLeft: SECTION_LEFT }} />}
    </Form>
  )
}

const SECTION_LEFT = 300

// 一节：左边标题 + 一句说明，右边字段；上面一条分隔线
function Section({ title, text, children, first = false }: { title: string; text: string; children: React.ReactNode; first?: boolean }) {
  return (
    <section
      style={{
        display: 'grid',
        gridTemplateColumns: `${SECTION_LEFT - 40}px minmax(0, 1fr)`,
        columnGap: 40,
        padding: first ? '0 0 8px' : '24px 0 8px',
        borderTop: first ? undefined : `1px solid ${C.lineSoft}`,
      }}
    >
      <div>
        <h2 style={{ fontFamily: FONT_DISPLAY, fontSize: 18, fontWeight: 600, color: C.pine, margin: '0 0 8px' }}>{title}</h2>
        <p style={{ margin: 0, fontSize: 13, lineHeight: 1.6, color: C.soft }}>{text}</p>
      </div>
      <div style={{ maxWidth: 620 }}>{children}</div>
    </section>
  )
}
