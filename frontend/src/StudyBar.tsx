import { useEffect, useState } from 'react'
import { Alert, Button, Input, Modal, Select, Typography } from 'antd'
import {
  ApiError,
  createDatapoint,
  createProject,
  listDatapoints,
  listProjects,
  type Datapoint,
  type Project,
} from './api'
import { EditorOnly } from './ui'
import { lastStudy, rememberStudy } from './remember'

// 侧栏里的“当前研究”：选择 project 和 datapoint；新建时点 “+ New”，在对话框里输入名字。
// 选中的 datapoint 通过 onSelect 交给 App，后面各步骤都针对它工作。

interface Props {
  // 选中的 datapoint（null = 还没选）；refreshKey 变了就重新读 datapoint 列表（如保存了 Goal & Scope）
  onSelect: (datapoint: Datapoint | null) => void
  refreshKey?: number
  // 从 Dashboard 打开某个 datapoint（key 每次都不同，同一个也能再打开一次）
  request?: { projectId: number; datapointId: number; key: number } | null
  // 12/21 用户：新用户不容易发现“先导入”→ 新建 datapoint 后通知 App（App 直接打开 Inventory 的导入）
  onCreated?: (datapoint: Datapoint) => void
}

function message(e: unknown) {
  return e instanceof ApiError ? e.message : 'Something went wrong.'
}

type Creating = 'project' | 'datapoint' | null

export default function StudyBar({ onSelect, refreshKey = 0, request = null, onCreated }: Props) {
  const [projects, setProjects] = useState<Project[]>([])
  const [projectId, setProjectId] = useState<number | null>(null)
  const [datapoints, setDatapoints] = useState<Datapoint[]>([])
  const [datapointId, setDatapointId] = useState<number | null>(null)
  const [creating, setCreating] = useState<Creating>(null)
  const [newName, setNewName] = useState('')
  const [error, setError] = useState<string | null>(null)
  // 从 Dashboard 打开：新的请求先切到它的项目，等那个 datapoint 出现在列表里再选中。
  // 在渲染时按 props 调整 state（React 推荐的写法，不用 effect，少一轮重复渲染）
  const [handledKey, setHandledKey] = useState<number | null>(null)
  const [pendingId, setPendingId] = useState<number | null>(null)
  if (request && request.key !== handledKey) {
    setHandledKey(request.key)
    setPendingId(request.datapointId)
    if (projectId !== request.projectId) setProjectId(request.projectId)
  }
  if (pendingId !== null && datapoints.some((d) => d.id === pendingId)) {
    setDatapointId(pendingId)
    setPendingId(null)
  }

  // 第一次显示：读项目列表，默认选第一个
  useEffect(() => {
    listProjects()
      .then((ps) => {
        setProjects(ps)
        // 12/21：上次看的项目还在就打开它，否则第一个
        const saved = lastStudy()
        if (ps.length > 0) setProjectId(saved && ps.some((p) => p.id === saved.projectId) ? saved.projectId : ps[0].id)
      })
      .catch((e) => setError(message(e)))
  }, [])

  // 换了项目（或 refreshKey 变了）：读这个项目的 datapoint 列表
  useEffect(() => {
    if (projectId === null) return
    listDatapoints(projectId)
      .then((dps) => {
        setDatapoints(dps)
        // 原来选中的还在就保留，否则选第一个（从 Dashboard 打开的在渲染时再换成那一个）
        setDatapointId((current) => {
          if (dps.some((d) => d.id === current)) return current
          const saved = lastStudy()?.datapointId // 12/21：刷新后回到上次的研究
          return saved != null && dps.some((d) => d.id === saved) ? saved : (dps[0]?.id ?? null)
        })
      })
      .catch((e) => setError(message(e)))
  }, [projectId, refreshKey])

  // 选中的 datapoint 变了 → 告诉 App
  useEffect(() => {
    onSelect(datapoints.find((d) => d.id === datapointId) ?? null)
    if (projectId !== null && datapointId !== null) rememberStudy(projectId, datapointId)
  }, [datapointId, datapoints, onSelect, projectId])

  function open(what: Creating) {
    setNewName('')
    setCreating(what)
  }

  async function create() {
    const name = newName.trim()
    if (!name) return
    try {
      if (creating === 'project') {
        const p = await createProject(name)
        setProjects((ps) => [...ps, p])
        setProjectId(p.id)
        setDatapoints([])
        setDatapointId(null)
      } else if (creating === 'datapoint' && projectId !== null) {
        const d = await createDatapoint(projectId, name)
        setDatapoints((ds) => [...ds, d])
        setDatapointId(d.id)
        onCreated?.(d)
      }
      setCreating(null)
      setError(null)
    } catch (e) {
      setError(message(e))
    }
  }

  const label = (text: string, onNew: () => void, disabled = false) => (
    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', marginBottom: 4 }}>
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        {text}
      </Typography.Text>
      <EditorOnly>
        <Button type="link" size="small" style={{ padding: 0, height: 'auto' }} disabled={disabled} onClick={onNew}>
          + New
        </Button>
      </EditorOnly>
    </div>
  )

  return (
    <div>
      {label('Project', () => open('project'))}
      <Select
        aria-label="Project"
        style={{ width: '100%', marginBottom: 12 }}
        placeholder="No project yet"
        value={projectId ?? undefined}
        options={projects.map((p) => ({ value: p.id, label: p.name }))}
        onChange={(id) => setProjectId(id)}
      />
      {label('Datapoint', () => open('datapoint'), projectId === null)}
      <Select
        aria-label="Datapoint"
        style={{ width: '100%' }}
        placeholder="No datapoint yet"
        disabled={projectId === null}
        value={datapointId ?? undefined}
        options={datapoints.map((d) => ({ value: d.id, label: d.name }))}
        onChange={(id) => setDatapointId(id)}
      />
      {error && <Alert style={{ marginTop: 8 }} type="error" showIcon title={error} />}

      <Modal
        open={creating !== null}
        title={creating === 'project' ? 'New project' : 'New datapoint'}
        okText="Create"
        okButtonProps={{ disabled: !newName.trim() }}
        onOk={create}
        onCancel={() => setCreating(null)}
        destroyOnHidden
      >
        <Typography.Paragraph type="secondary">
          {creating === 'project'
            ? 'A project groups related studies, for example one client or one service type.'
            : 'A datapoint is one LCA study, for example one contract or one product.'}
        </Typography.Paragraph>
        <Input
          autoFocus
          aria-label={creating === 'project' ? 'New project name' : 'New datapoint name'}
          placeholder={creating === 'project' ? 'e.g. Security services' : 'e.g. Contract 2025'}
          value={newName}
          onChange={(e) => setNewName(e.target.value)}
          onPressEnter={create}
        />
      </Modal>
    </div>
  )
}
