import { useEffect, useState } from 'react'
import { Alert, Button, Input, Select, Space, Tag, Typography } from 'antd'
import {
  ApiError,
  createDatapoint,
  createProject,
  listDatapoints,
  listProjects,
  type Datapoint,
  type Project,
} from './api'

// 页面顶部的“当前研究”栏：选择或新建 project 和 datapoint。
// 选中的 datapoint 通过 onSelect 交给 App，后面各步骤都针对它工作。

interface Props {
  // 选中的 datapoint（null = 还没选）；refreshKey 变了就重新读 datapoint 列表（如保存了 Goal & Scope）
  onSelect: (datapoint: Datapoint | null) => void
  refreshKey?: number
  // 从 Dashboard 打开某个 datapoint（key 每次都不同，同一个也能再打开一次）
  request?: { projectId: number; datapointId: number; key: number } | null
}

function message(e: unknown) {
  return e instanceof ApiError ? e.message : 'Something went wrong.'
}

export default function StudyBar({ onSelect, refreshKey = 0, request = null }: Props) {
  const [projects, setProjects] = useState<Project[]>([])
  const [projectId, setProjectId] = useState<number | null>(null)
  const [datapoints, setDatapoints] = useState<Datapoint[]>([])
  const [datapointId, setDatapointId] = useState<number | null>(null)
  const [newProject, setNewProject] = useState('')
  const [newDatapoint, setNewDatapoint] = useState('')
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
        if (ps.length > 0) setProjectId(ps[0].id)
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
        setDatapointId((current) =>
          dps.some((d) => d.id === current) ? current : (dps[0]?.id ?? null),
        )
      })
      .catch((e) => setError(message(e)))
  }, [projectId, refreshKey])

  // 选中的 datapoint 变了 → 告诉 App
  useEffect(() => {
    onSelect(datapoints.find((d) => d.id === datapointId) ?? null)
  }, [datapointId, datapoints, onSelect])

  async function addProject() {
    if (!newProject.trim()) return
    try {
      const p = await createProject(newProject)
      setProjects((ps) => [...ps, p])
      setProjectId(p.id)
      setDatapoints([])
      setDatapointId(null)
      setNewProject('')
      setError(null)
    } catch (e) {
      setError(message(e))
    }
  }

  async function addDatapoint() {
    if (projectId === null || !newDatapoint.trim()) return
    try {
      const d = await createDatapoint(projectId, newDatapoint)
      setDatapoints((ds) => [...ds, d])
      setDatapointId(d.id)
      setNewDatapoint('')
      setError(null)
    } catch (e) {
      setError(message(e))
    }
  }

  const selected = datapoints.find((d) => d.id === datapointId)

  return (
    <Space orientation="vertical" style={{ width: '100%', marginTop: 16 }}>
      <Space wrap align="center">
        <Typography.Text strong>Project</Typography.Text>
        <Select
          aria-label="Project"
          style={{ minWidth: 200 }}
          placeholder="No project yet"
          value={projectId ?? undefined}
          options={projects.map((p) => ({ value: p.id, label: p.name }))}
          onChange={(id) => setProjectId(id)}
        />
        <Space.Compact>
          <Input
            aria-label="New project name"
            placeholder="New project"
            value={newProject}
            onChange={(e) => setNewProject(e.target.value)}
            onPressEnter={addProject}
          />
          <Button onClick={addProject}>Add</Button>
        </Space.Compact>

        <Typography.Text strong style={{ marginLeft: 16 }}>
          Datapoint
        </Typography.Text>
        <Select
          aria-label="Datapoint"
          style={{ minWidth: 200 }}
          placeholder="No datapoint yet"
          disabled={projectId === null}
          value={datapointId ?? undefined}
          options={datapoints.map((d) => ({ value: d.id, label: d.name }))}
          onChange={(id) => setDatapointId(id)}
        />
        <Space.Compact>
          <Input
            aria-label="New datapoint name"
            placeholder="New datapoint"
            disabled={projectId === null}
            value={newDatapoint}
            onChange={(e) => setNewDatapoint(e.target.value)}
            onPressEnter={addDatapoint}
          />
          <Button disabled={projectId === null} onClick={addDatapoint}>
            Add
          </Button>
        </Space.Compact>
        {selected && (
          <Tag color={selected.goal_scope_complete ? 'green' : 'default'}>
            {selected.goal_scope_complete ? 'Goal & scope set' : 'Goal & scope not set'}
          </Tag>
        )}
      </Space>
      {error && <Alert type="error" showIcon title={error} />}
    </Space>
  )
}
