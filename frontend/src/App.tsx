import { useCallback, useEffect, useState } from 'react'
import { Alert, ConfigProvider, Empty, Layout, Steps, Typography } from 'antd'
import { fetchHealth, type Datapoint, type HealthStatus } from './api'
import GoalScopePage from './GoalScopePage'
import StudyBar from './StudyBar'
import ResultsPage from './ResultsPage'
import ReviewPage from './ReviewPage'
import UploadPage from './UploadPage'

const { Header, Content } = Layout

// 步骤：① Goal & Scope（M0）+ Detailed Design 第 4 节的三张线框图
const STEPS = [
  { title: 'Goal & Scope', content: 'Define the study' },
  { title: 'Upload', content: 'Upload and import a matrix' },
  { title: 'Review', content: 'Review suggested factors' },
  { title: 'Results', content: 'Impact results and export' },
]

const STATUS_TEXT: Record<HealthStatus, { type: 'info' | 'success' | 'error'; text: string }> = {
  checking: { type: 'info', text: 'Checking backend connection…' },
  ok: { type: 'success', text: 'Backend connected' },
  error: { type: 'error', text: 'Backend not reachable — is the FastAPI server running on port 8000?' },
}

function App() {
  // state：当前在第几步、后端状态。state 一变，界面自动重新显示
  const [current, setCurrent] = useState(0)
  const [health, setHealth] = useState<HealthStatus>('checking')
  const [datapoint, setDatapoint] = useState<Datapoint | null>(null)
  // 每次保存 Goal & Scope 加 1 → StudyBar 重新读列表，更新“已设置”标记
  const [refreshKey, setRefreshKey] = useState(0)
  // 从结果页的完整性列表点一条 flow：跳到审核页（或导入页）并定位到它
  const [focusActivity, setFocusActivity] = useState<number | null>(null)
  const openFlow = useCallback((activityId: number, step: 'upload' | 'review') => {
    setFocusActivity(activityId)
    setCurrent(step === 'upload' ? 1 : 2)
  }, [])
  // useCallback：保证传给 StudyBar 的函数不会每次重新创建（否则它的 useEffect 会反复触发）
  const handleSelect = useCallback((d: Datapoint | null) => setDatapoint(d), [])

  // 页面第一次显示时，调用一次后端健康检查
  useEffect(() => {
    fetchHealth().then(setHealth)
  }, [])

  return (
    <ConfigProvider theme={{ token: { borderRadius: 2, colorPrimary: '#3a7d5c' } }}>
      <Layout style={{ minHeight: '100vh' }}>
        <Header style={{ background: '#fff', borderBottom: '1px solid #e5e5e5' }}>
          <Typography.Text strong style={{ fontSize: 16 }}>
            AI-Assisted LCA Platform
          </Typography.Text>
        </Header>
        <Content style={{ padding: 24, maxWidth: 1100, width: '100%', margin: '0 auto' }}>
          <Steps
            current={current}
            onChange={(step) => {
              setFocusActivity(null)
              setCurrent(step)
            }}
            items={STEPS}
          />
          <Alert
            style={{ marginTop: 24 }}
            type={STATUS_TEXT[health].type}
            title={STATUS_TEXT[health].text}
            showIcon
          />
          <StudyBar onSelect={handleSelect} refreshKey={refreshKey} />
          {current === 0 &&
            (datapoint ? (
              <GoalScopePage
                key={datapoint.id} // 换 datapoint 时整页重建，表单不会残留上一个的内容
                datapointId={datapoint.id}
                onSaved={() => setRefreshKey((k) => k + 1)}
              />
            ) : (
              <Empty
                style={{ marginTop: 48 }}
                description="Create a project and a datapoint above to define its goal and scope."
              />
            ))}
          {current === 1 && (
            <UploadPage
              key={datapoint?.id ?? 'none'} // 换 datapoint 时整页重建
              datapoint={datapoint}
              onImported={() => setRefreshKey((k) => k + 1)}
            />
          )}
          {current === 2 && (
            <ReviewPage key={datapoint?.id ?? 'none'} datapoint={datapoint} focusActivityId={focusActivity} />
          )}
          {current === 3 && (
            <ResultsPage key={datapoint?.id ?? 'none'} datapoint={datapoint} onOpenFlow={openFlow} />
          )}
        </Content>
      </Layout>
    </ConfigProvider>
  )
}

export default App
