import { useEffect, useState } from 'react'
import { Alert, Button, Input, Segmented, Table, message } from 'antd'
import { addFactor, listFactorSources, searchFactors, type Factor, type ManualFactorInput } from './api'
import { geographyLabel, sourceLabel } from './format'
import Icon from './Icon'
import { C, NUM } from './theme'
import ManualFactorDrawer from './ManualFactorDrawer'
import { Badge, Card, Mono, PageHeader } from './ui'

// Library → Emission factors：搜索因子库（ecoinvent、SEFR、文献、研究员加的；GET /factors?q=&source=）。
// 和审核页的“搜索因子库”同一个接口，只是这里不选给活动。
// 12/15 用户：右上角 Add a factor（同审核页的录入抽屉，存成 M 编号）+ 按来源筛选（只列库里有的来源）；不能修改因子。

const EXAMPLES = ['electricity', 'diesel', 'paper', 'waste incineration']
// 来源的短名字（筛选按钮用）：文献 / 研究员录入的名字太长
const shortSource = (s: string) => (s === 'Researcher-entered' ? 'Researcher' : sourceLabel(s))

export default function FactorsPage() {
  const [q, setQ] = useState('')
  const [results, setResults] = useState<Factor[] | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [sources, setSources] = useState<{ name: string; factors: number }[]>([])
  const [source, setSource] = useState('') // '' = 所有来源
  const [adding, setAdding] = useState(false)
  const [toast, toastHolder] = message.useMessage()

  const loadSources = () =>
    listFactorSources()
      .then(setSources)
      .catch(() => {}) // 读不到来源只是少了筛选，搜索照常
  useEffect(() => {
    void loadSources()
  }, [])

  // 有搜索词：按词找（可限来源）；没有词但选了来源：列出这个来源的因子
  const search = async (text: string, from = source) => {
    if (!text.trim() && !from) {
      setResults(null)
      return
    }
    setLoading(true)
    setError(null)
    try {
      setResults(await searchFactors(text.trim(), from || undefined))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setLoading(false)
    }
  }

  const save = async (input: ManualFactorInput) => {
    try {
      const f = await addFactor(input)
      toast.success(`Saved: ${f.name} (${f.code})`)
      void loadSources()
      setSource('Researcher-entered')
      void search('', 'Researcher-entered')
      return true
    } catch (e) {
      toast.error((e as Error).message)
      return false
    }
  }

  return (
    <>
      {toastHolder}
      {adding && (
        <ManualFactorDrawer
          activity={undefined}
          title="Add a factor"
          saveLabel="Save"
          onClose={() => setAdding(false)}
          onSave={save}
        />
      )}
      <PageHeader
        title="Emission factors"
        subtitle="The factor library: ecoinvent, the Singapore Emission Factors Registry (SEFR), literature and researcher-entered factors."
        actions={
          <Button icon={<Icon name="plus" size={16} />} onClick={() => setAdding(true)}>
            Add a factor
          </Button>
        }
      />
      <Card padding="22px 24px 24px">
        <Input.Search
          autoFocus
          allowClear
          aria-label="Search emission factors"
          placeholder="Words in the factor name, or a code such as S0299"
          prefix={
            <span style={{ color: C.muted, display: 'flex' }}>
              <Icon name="search" size={16} />
            </span>
          }
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onSearch={(v) => void search(v)}
          enterButton="Search"
          loading={loading}
          style={{ maxWidth: 520 }} // 10/28 用户：搜索框小一点——和其他页的输入框同高（不再用 large），宽度 640 → 520
        />
        {sources.length > 1 && (
          <div style={{ marginTop: 14 }}>
            <Segmented
              aria-label="Source"
              value={source}
              onChange={(v) => {
                setSource(v)
                void search(q, v)
              }}
              // 12/21 用户：按钮大小不一 → 短名字 + 一样宽，数字浅色（和 Match & review 的筛选一样）
              options={[
                { value: '', name: 'All', n: sources.reduce((a, s) => a + s.factors, 0) },
                ...sources.map((s) => ({ value: s.name, name: shortSource(s.name), n: s.factors })),
              ].map((o) => ({
                value: o.value,
                label: (
                  <span style={{ display: 'inline-flex', justifyContent: 'center', gap: 5, minWidth: 64 }}>
                    <span>{o.name}</span>
                    <span style={{ color: C.faint, ...NUM }}>{o.n.toLocaleString('en')}</span>
                  </span>
                ),
              }))}
            />
          </div>
        )}
        {error && <Alert style={{ marginTop: 16 }} type="error" showIcon title={error} />}
        <div style={{ marginTop: 20 }}>
          {results === null ? (
            // 12/21 用户：没搜索时下半页是空的 → 一块居中的提示 + 几个可以直接点的例子
            <div style={{ padding: '36px 0 28px', textAlign: 'center', color: C.muted, fontSize: 13.5 }}>
              <div style={{ color: C.faint, display: 'flex', justifyContent: 'center', marginBottom: 10 }}>
                <Icon name="search" size={26} />
              </div>
              <div style={{ color: C.soft, fontSize: 14.5, fontWeight: 500, marginBottom: 4 }}>Search the library or pick a source</div>
              <div>Every word must appear in the factor name; up to 30 matches are shown.</div>
              <div style={{ marginTop: 14, display: 'flex', gap: 8, alignItems: 'center', justifyContent: 'center', flexWrap: 'wrap' }}>
                <span>Try</span>
                {EXAMPLES.map((ex) => (
                  <Button
                    key={ex}
                    size="small"
                    onClick={() => {
                      setQ(ex)
                      void search(ex)
                    }}
                  >
                    {ex}
                  </Button>
                ))}
              </div>
            </div>
          ) : (
            <Table<Factor>
              rowKey="id"
              dataSource={results}
              pagination={false}
              // 10/30：名字列用剩下的空间（其他列收窄），窗口窄时整表左右滚动，名字不再折成三行
              tableLayout="fixed"
              scroll={{ x: 780 }}
              locale={{ emptyText: 'No factor contains all of these words.' }}
              columns={[
                { title: 'Code', dataIndex: 'code', width: 110, render: (c: string) => <Mono muted>{c}</Mono> },
                { title: 'Name', dataIndex: 'name', render: (n: string) => <span style={{ fontWeight: 500 }}>{n}</span> },
                { title: 'Unit', dataIndex: 'unit', width: 100, render: (u: string) => <Mono muted>{u}</Mono> },
                { title: 'Region', dataIndex: 'geography', width: 130, render: (g: string | null) => geographyLabel(g) },
                {
                  title: 'Source',
                  dataIndex: 'source',
                  width: 120,
                  render: (s: string) => <Badge kind="grey">{sourceLabel(s)}</Badge>,
                },
              ]}
            />
          )}
        </div>
      </Card>
    </>
  )
}
