import { useEffect, useState } from 'react'
import { Empty, Spin } from 'antd'
import {
  getAuditLog,
  getLatestRun,
  listImportedFiles,
  type AgentRun,
  type AuditEntry,
  type ImportedFile,
} from './api'
import Icon, { type IconName } from './Icon'
import { C } from './theme'
import { whenText } from './format'

// 最近操作（Overview 卡片、“View all”抽屉共用）：
// 导入文件 + Agent 的运行（分类、匹配）+ 研究员的审核决定（审计日志）。
// 平时同一天同一种决定合成一条（“You accepted 7 factors”）；full = 抽屉里逐条列出。

interface Item {
  key: string
  icon: IconName
  agent: boolean // Agent 做的（浅绿图标）还是人做的（灰图标）
  text: string
  at: string
}

const plural = (n: number, word: string) =>
  `${n} ${n === 1 ? word : word.endsWith('y') ? `${word.slice(0, -1)}ies` : `${word}s`}`

// 一种决定 → [单条时的动词, 合成后的一句话]
const DECISION: Record<string, [string, (n: number) => string]> = {
  accept: ['Accepted', (n) => `You accepted ${plural(n, 'factor')}`],
  batch_accept: ['Accepted', (n) => `You accepted ${plural(n, 'factor')}`],
  choose: ['Changed', (n) => `You changed ${plural(n, 'factor')}`],
  no_suitable: ['No suitable factor', (n) => `You marked ${plural(n, 'flow')} as having no suitable factor`],
  reopen: ['Reopened', (n) => `You reopened ${plural(n, 'decision')}`],
  set_category: ['Category', (n) => `You changed ${plural(n, 'category')}`],
  set_conversion: ['Unit conversion', (n) => `You added ${plural(n, 'unit conversion')}`],
  remove_conversion: ['Removed conversion', (n) => `You removed ${plural(n, 'unit conversion')}`],
  // 数据问题（FR-16）：确认“没问题”或撤销
  dismiss_data_check: ['Checked data issue', (n) => `You checked ${plural(n, 'data issue')}`],
  reopen_data_check: ['Reopened data issue', (n) => `You reopened ${plural(n, 'data issue')}`],
}
const OTHER: [string, (n: number) => string] = ['Updated', (n) => `You updated ${plural(n, 'item')}`]


function runItem(r: AgentRun | null): Item | null {
  if (!r || !r.finished_at) return null
  const what = r.kind === 'match' ? 'suggested factors for' : 'classified'
  const text =
    r.status === 'succeeded'
      ? `Agent ${what} ${plural(r.total, 'activity')}`
      : `Agent ${r.kind === 'match' ? 'matching' : 'classification'} failed`
  return { key: `run-${r.id}`, icon: 'sparkle', agent: true, text, at: r.finished_at }
}

function decisionItems(entries: AuditEntry[], full: boolean): Item[] {
  if (full) {
    return entries.map((e) => {
      const [verb] = DECISION[e.action] ?? OTHER
      const after = (e.after?.chosen_factor as string | undefined) ?? (e.after?.category as string | undefined)
      return {
        key: `a-${e.id}`,
        icon: 'check' as IconName,
        agent: false,
        text: `${verb}: ${e.activity}${after ? ` → ${after}` : ''}`,
        at: e.at,
      }
    })
  }
  // 同一天、同一种决定合成一条
  const groups = new Map<string, { n: number; at: string; say: (n: number) => string }>()
  for (const e of entries) {
    const [, say] = DECISION[e.action] ?? OTHER
    const key = `${say(1)}|${e.at.slice(0, 10)}`
    const g = groups.get(key)
    if (g) {
      g.n += 1
      if (e.at > g.at) g.at = e.at
    } else groups.set(key, { n: 1, at: e.at, say })
  }
  return [...groups.entries()].map(([key, g]) => ({ key, icon: 'check' as IconName, agent: false, text: g.say(g.n), at: g.at }))
}

function importItem(f: ImportedFile): Item {
  return { key: `f-${f.id}`, icon: 'upload', agent: false, text: `Imported ${f.filename}, ${plural(f.activities, 'activity')}`, at: f.uploaded_at }
}

export default function RecentActivity({
  datapointId,
  refreshKey = 0,
  limit = 3,
  compact = false,
  full = false,
}: {
  datapointId: number
  refreshKey?: number
  limit?: number
  compact?: boolean
  full?: boolean
}) {
  const [items, setItems] = useState<Item[] | null>(null)

  useEffect(() => {
    let active = true
    Promise.all([
      listImportedFiles(datapointId).catch(() => [] as ImportedFile[]),
      getLatestRun(datapointId, 'classify').catch(() => null),
      getLatestRun(datapointId, 'match').catch(() => null),
      getAuditLog(datapointId).catch(() => [] as AuditEntry[]),
    ]).then(([files, classify, match, audit]) => {
      if (!active) return
      const all = [
        ...files.map(importItem),
        ...[runItem(classify), runItem(match)].filter((x): x is Item => x !== null),
        ...decisionItems(audit, full),
      ].sort((a, b) => (a.at < b.at ? 1 : -1))
      setItems(all)
    })
    return () => {
      active = false
    }
  }, [datapointId, refreshKey, full])

  if (items === null) return <Spin size="small" />
  if (items.length === 0) {
    return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="Nothing has happened in this study yet." />
  }
  const shown = full ? items : items.slice(0, limit)
  return (
    <div role="list" aria-label="Recent activity">
      {shown.map((it, i) => (
        <div
          role="listitem"
          key={it.key}
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 14,
            padding: compact ? '9px 0' : '12px 0',
            borderBottom: i < shown.length - 1 ? `1px solid ${C.lineSoft}` : undefined,
          }}
        >
          <span
            style={{
              width: 32,
              height: 32,
              borderRadius: 10,
              flex: 'none',
              display: 'grid',
              placeItems: 'center',
              background: it.agent ? C.leafTint : C.lineSoft,
              color: it.agent ? C.leaf : C.soft,
            }}
          >
            <Icon name={it.icon} size={16} />
          </span>
          <span style={{ flex: 1, minWidth: 0, fontSize: compact ? 14 : 15 }}>{it.text}</span>
          <span style={{ color: C.muted, fontSize: 13, whiteSpace: 'nowrap' }}>{whenText(it.at)}</span>
        </div>
      ))}
    </div>
  )
}
