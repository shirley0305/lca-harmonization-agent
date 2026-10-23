import { useState } from 'react'
import { Alert, Input, Table } from 'antd'
import { searchFactors, type Factor } from './api'
import { geographyLabel, sourceLabel } from './format'
import Icon from './Icon'
import { C } from './theme'
import { Badge, Card, Mono, PageHeader } from './ui'

// Library → Emission factors：搜索因子库（ecoinvent、SEFR、文献因子；GET /factors?q=）。
// 和审核页的“搜索因子库”同一个接口，只是这里只看不选。

export default function FactorsPage() {
  const [q, setQ] = useState('')
  const [results, setResults] = useState<Factor[] | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const search = async (text: string) => {
    if (!text.trim()) return
    setLoading(true)
    setError(null)
    try {
      setResults(await searchFactors(text.trim()))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setLoading(false)
    }
  }

  return (
    <>
      <PageHeader
        title="Emission factors"
        subtitle="The factor library: ecoinvent, the Singapore Emission Factors Registry (SEFR) and literature factors."
      />
      <Card padding="22px 24px 24px">
        <Input.Search
          autoFocus
          size="large"
          allowClear
          aria-label="Search emission factors"
          placeholder="Words in the factor name, or a code such as S0299"
          prefix={
            <span style={{ color: C.muted, display: 'flex' }}>
              <Icon name="search" size={17} />
            </span>
          }
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onSearch={search}
          enterButton="Search"
          loading={loading}
          style={{ maxWidth: 640 }}
        />
        {error && <Alert style={{ marginTop: 16 }} type="error" showIcon title={error} />}
        <div style={{ marginTop: 20 }}>
          {results === null ? (
            <p style={{ color: C.muted, margin: 0 }}>
              Every word must appear in the factor name. Up to 30 matches are shown, all regions of a dataset included.
            </p>
          ) : (
            <Table<Factor>
              rowKey="id"
              dataSource={results}
              pagination={false}
              locale={{ emptyText: 'No factor contains all of these words.' }}
              columns={[
                { title: 'Code', dataIndex: 'code', width: 110, render: (c: string) => <Mono muted>{c}</Mono> },
                { title: 'Name', dataIndex: 'name', render: (n: string) => <span style={{ fontWeight: 500 }}>{n}</span> },
                { title: 'Unit', dataIndex: 'unit', width: 130, render: (u: string) => <Mono muted>{u}</Mono> },
                { title: 'Region', dataIndex: 'geography', width: 170, render: (g: string | null) => geographyLabel(g) },
                {
                  title: 'Source',
                  dataIndex: 'source',
                  width: 140,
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
