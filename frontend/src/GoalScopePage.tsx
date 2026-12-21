import { useEffect, useState } from 'react'
import { Alert, Button, Form, Input, InputNumber, Select, Spin, Tooltip } from 'antd'
import Icon from './Icon'
import Status from './Status'
import { C, FONT_DISPLAY, HELP_TIP, NUM } from './theme'
import { Amp, ArrowLink, EditorOnly } from './ui'
import {
  ApiError,
  type GoalScope,
  getGoalScope,
  listImpactCategories,
  saveGoalScope,
  type GoalScopeInput,
  type ImpactCategory,
} from './api'
import StageAllocationFields from './StageAllocationFields'

// LCA 第 ① 步 Goal & Scope（M0，FR-25）：研究目的、功能单位和参考流、系统边界（阶段）、
// 截断规则、时间 / 地域、要报告的影响指标。功能单位、参考流、指标必填——
// 没有它们后面算不出“每功能单位”的结果（ADVISE 没设功能单位就没有结果，见 Project 文档 02）。
// 阶段可以先空着：第 ② 步导入 Matrix 时自动采用文件里的阶段，之后回到这里可以改（10/19）。
// 导入过带 Conversion 列的 Matrix 时，参考流数量下面提示文件里的换算系数，一键填入。

// 还没选过指标时的默认值：GWP100（专家口径）+ CED + 用水（见 00“功能范围”M4）
const DEFAULT_CATEGORIES = ['gwp100', 'ced_total', 'recipe_h_water_use']

// 表单里的值：阶段在表单里是 [{name}] 列表（方便增删），保存时再变回 string[]
interface FormValues extends Omit<GoalScopeInput, 'stages' | 'allocations'> {
  // 12/15：每个阶段可带分摊（这份研究的量、整个组织的量、依据）
  stages: StageRow[]
}

interface StageRow {
  name: string
  amount?: number | null
  total?: number | null
  basis?: string | null
}

interface Props {
  datapointId: number
  onSaved?: () => void // 保存成功后通知 App（刷新顶栏的“已设置”状态）
  // 12/21 用户：新用户不容易发现“先导入”→ 还没有活动时页面顶部提示先导入，按钮去 Inventory
  hasActivities?: boolean
  onImport?: () => void
}

export default function GoalScopePage({ datapointId, onSaved, hasActivities, onImport }: Props) {
  const [form] = Form.useForm<FormValues>()
  const [categories, setCategories] = useState<ImpactCategory[]>([])
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [savedAt, setSavedAt] = useState<string | null>(null)
  const [fileRef, setFileRef] = useState<GoalScope['file_reference']>(null)
  // 读回来的内容先放这里，表单显示出来时作为初始值（10/26 修：以前在表单还没显示时就 setFieldsValue，控制台有警告）
  const [initial, setInitial] = useState<Partial<FormValues>>({})

  // 读指标列表和这个 datapoint 已保存的内容，填进表单
  useEffect(() => {
    let active = true // 切换 datapoint 时，丢掉上一个还没回来的结果
    Promise.all([listImpactCategories(), getGoalScope(datapointId)])
      .then(([cats, gs]) => {
        if (!active) return
        setCategories(cats)
        setFileRef(gs.file_reference)
        const available = new Set(cats.map((c) => c.code))
        setInitial({
          goal: gs.goal,
          functional_unit: gs.functional_unit ?? '',
          reference_amount: gs.reference_amount ?? undefined,
          reference_unit: gs.reference_unit ?? '',
          stages: gs.stages.map((name) => {
            const a = (gs.allocations ?? []).find((x) => x.stage === name)
            return { name, amount: a?.amount ?? null, total: a?.total ?? null, basis: a?.basis ?? null }
          }),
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
  }, [datapointId])

  async function save(values: FormValues) {
    setSaving(true)
    setError(null)
    setSavedAt(null)
    try {
      await saveGoalScope(datapointId, {
        ...values,
        stages: values.stages.map((s) => s.name),
        // 12/15：填了两个数的阶段才分摊；每次保存都带上整张列表（删掉的分摊会被清除）
        allocations: values.stages
          .filter((s) => s.amount != null && s.total)
          .map((s) => ({ stage: s.name, amount: s.amount!, total: s.total!, basis: s.basis ?? null })),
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
    <>
      {hasActivities === false && (
        // 12/21 用户：灰底一行、句子后紧跟链接，不要前面的图标；14px、链接稍粗
        <div
          role="note"
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 10,
            maxWidth: 860,
            marginBottom: 22,
            padding: '12px 16px',
            background: C.canvas,
            borderRadius: 10,
            fontSize: 14,
            color: C.soft,
          }}
        >
          <span>
            <b style={{ color: C.ink, fontWeight: 600 }}>Have an expert Matrix? Import it first</b> and its stages fill in here.
            {onImport && (
              <span style={{ marginLeft: 12, whiteSpace: 'nowrap', fontWeight: 500 }}>
                <ArrowLink onClick={onImport}>Import file</ArrowLink>
              </span>
            )}
          </span>
        </div>
      )}
      <Form<FormValues>
        form={form}
        initialValues={initial}
        // 10/28 用户要“更规整”：每个字段一行——左边一列字段名（同一宽度、左对齐），右边输入框，所有输入框左边对齐；
        // 每节一个小标题（旁边 ? 点开看说明），节与节之间用分隔线
        layout="horizontal"
        labelCol={{ flex: `${LABEL_W}px` }}
        // 12/21：minWidth 0 → 内容宽的字段（影响指标多选框）不再被挤到字段名下面，和其他输入框对齐
        wrapperCol={{ flex: '1 1 0', style: { minWidth: 0 } }}
        labelAlign="left"
        labelWrap
        colon={false}
        onFinish={save}
        style={{ maxWidth: 860 }}
        requiredMark="optional"
      >
        <Section
          first
          title="Goal"
          text="The first of the four ISO 14040/44 steps. Everything that follows (inventory, impacts, interpretation) is read against what you set here, and you can come back to change it."
        >
          <Form.Item
            label="Goal of the study"
            name="goal"
            tooltip={{ title: "Why the study is done and who will use the results.", ...HELP_TIP, icon: helpIcon }}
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
          <Form.Item
            label="Reference flow amount"
            name="reference_amount"
            rules={[
              { required: true, message: 'Reference flow amount is required' },
              { type: 'number', min: Number.MIN_VALUE, message: 'Must be greater than 0' },
            ]}
            tooltip={{ title: "How many functional units the imported data covers, e.g. 1,000,000 for a contract of 1,000,000 m2 × man-days.", ...HELP_TIP, icon: helpIcon }}
          >
            <InputNumber style={{ width: '100%' }} placeholder="e.g. 1000000" />
          </Form.Item>
          <Form.Item label="Unit" name="reference_unit" rules={required('Unit')}>
            <Input placeholder="e.g. m2*man-day" />
          </Form.Item>
          {fileRef && (
            <div
              style={{
                marginLeft: LABEL_W,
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
          text="The life cycle stages included, in order. Activities are grouped by stage and the hotspot table has one column per stage. With a Matrix file, import it first: its stages are filled in here and can be edited afterwards."
        >
          <Form.Item label="Life cycle stages" required>
            <Form.List name="stages">
              {(fields, { add, remove, move }, { errors }) => (
                <>
                  {fields.length > 0 && (
                    <div style={{ borderTop: `1px solid ${C.lineSoft}`, marginBottom: 12 }}>
                      {fields.map((field, index) => (
                        <div key={field.key} style={{ padding: '8px 0', borderBottom: `1px solid ${C.lineSoft}` }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                          <span style={{ ...NUM, width: 18, color: C.muted, fontSize: 13 }}>{index + 1}</span>
                          <Form.Item name={[field.name, 'name']} rules={required('Stage name')} style={{ marginBottom: 0, flex: 1 }}>
                            <Input aria-label={`Stage ${index + 1}`} variant="borderless" placeholder="Stage name" style={{ paddingInline: 0 }} />
                          </Form.Item>
                          {/* 12/21 用户：Up / Down / Remove 三个字像正文，改成小图标按钮（悬停写意思） */}
                          <Tooltip title="Move up">
                            <Button
                              size="small"
                              type="text"
                              aria-label={`Move stage ${index + 1} up`}
                              disabled={index === 0}
                              onClick={() => move(index, index - 1)}
                              icon={<Icon name="chevronUp" size={16} />}
                            />
                          </Tooltip>
                          <Tooltip title="Move down">
                            <Button
                              size="small"
                              type="text"
                              aria-label={`Move stage ${index + 1} down`}
                              disabled={index === fields.length - 1}
                              onClick={() => move(index, index + 1)}
                              icon={<Icon name="chevron" size={16} />}
                            />
                          </Tooltip>
                          <Tooltip title="Remove stage">
                            <Button
                              size="small"
                              type="text"
                              aria-label={`Remove stage ${index + 1}`}
                              onClick={() => remove(field.name)}
                              icon={<Icon name="x" size={15} />}
                              style={{ color: C.muted }}
                            />
                          </Tooltip>
                        </div>
                        <StageAllocationFields fieldName={field.name} />
                        </div>
                      ))}
                    </div>
                  )}
                  <Button onClick={() => add({ name: '' })}>Add stage</Button>
                  <Form.ErrorList errors={errors} />
                </>
              )}
            </Form.List>
          </Form.Item>
          <Form.Item
            label="Cut-off rule"
            name="cut_off_rule"
            tooltip={{ title: "Which small flows may be left out and why, so readers know what the total does not include.", ...HELP_TIP, icon: helpIcon }}
          >
            <Input placeholder="e.g. Flows below 1% of total mass are excluded" />
          </Form.Item>
        </Section>

        <Section
          title="Time and geography"
          text="When and where the activities took place. Emission factors depend on both, for example a country's electricity grid in a given year, so the agent and the reviewer use them to judge which factor fits."
        >
          <Form.Item label="Time period" name="time_period">
            <Input placeholder="e.g. 2025-01 to 2025-12" />
          </Form.Item>
          <Form.Item label="Geography" name="geography">
            <Input placeholder="e.g. Singapore" />
          </Form.Item>
        </Section>

        <Section
          title="Impact categories"
          text="The environmental effects to calculate. Singapore (SEFR) and literature factors give GWP100 only, so other categories may cover fewer flows."
        >
          <Form.Item
            label="Categories to report"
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

      </Form>
      {/* 12/21 用户：表单照旧靠左，只有保存按钮放在白色卡片的正中 → 按钮这一行放到表单外面、铺满卡片，
          三列（左空 / 按钮 / 保存时间）让按钮始终在正中；表单外的按钮用 form.submit() 提交 */}
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: '1fr auto 1fr',
          alignItems: 'center',
          gap: 16,
          paddingTop: 24,
          borderTop: `1px solid ${C.line}`,
        }}
      >
        <span />
        <EditorOnly>
          <Button type="primary" loading={saving} onClick={() => form.submit()}>
            Save goal and scope
          </Button>
        </EditorOnly>
        <span>{savedAt && <Status tone="done">Saved at {savedAt}</Status>}</span>
      </div>
      {error && <Alert type="error" showIcon title={error} style={{ marginTop: 16 }} />}
    </>
  )
}

const LABEL_W = 236 // 字段名那一列的宽度

// 字段名旁的 ? 用和节标题旁同一个图标；鼠标在两种 ? 上都是手形光标（10/28 用户定；以前一个是手形、一个是问号光标，图标也不一样）
// 10/30：字段名旁的 ? 原来比文字高约 2 px（和节标题旁的 ? 不一致）→ 往下挪 2 px，和文字居中对齐；和文字的间距同节标题（6 px）
const helpIcon = (
  <span style={{ display: 'inline-flex', color: C.muted, cursor: 'pointer', position: 'relative', top: 2, marginInlineStart: 2 }}>
    <Icon name="help" size={15} />
  </span>
)

// 一节：小标题（旁边 ? 悬停看说明），下面是这一节的字段；上面一条分隔线
// 10/28 用户：说明文字平时收起，鼠标放到 ? 上才显示（字段的说明同样放在字段名旁的 ? 里）
function Section({ title, text, children, first = false }: { title: string; text: string; children: React.ReactNode; first?: boolean }) {
  return (
    <section style={{ padding: first ? '0 0 6px' : '22px 0 6px', borderTop: first ? undefined : `1px solid ${C.lineSoft}` }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 16 }}>
        <h2 style={{ fontFamily: FONT_DISPLAY, fontSize: 17, fontWeight: 600, color: C.pine, margin: 0 }}><Amp>{title}</Amp></h2>
        <Tooltip title={text} {...HELP_TIP}>
          <button
            type="button"
            aria-label={`About ${title}`}
            style={{ border: 0, background: 'none', padding: 2, cursor: 'pointer', color: C.muted, display: 'flex' }}
          >
            <Icon name="help" size={15} />
          </button>
        </Tooltip>
      </div>
      {children}
    </section>
  )
}
