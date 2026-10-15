import { useEffect, useState } from 'react'
import { Alert, ConfigProvider, Layout, Steps, Typography } from 'antd'
import { fetchHealth, type HealthStatus } from './api'
import UploadPage from './UploadPage'

const { Header, Content } = Layout

// 三个步骤，对应 Detailed Design 第 4 节的三张线框图
const STEPS = [
  { title: 'Upload', content: 'Upload and preview a file' },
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
          <Steps current={current} onChange={setCurrent} items={STEPS} />
          <Alert
            style={{ marginTop: 24 }}
            type={STATUS_TEXT[health].type}
            title={STATUS_TEXT[health].text}
            showIcon
          />
          {current === 0 ? (
            <UploadPage />
          ) : (
            <Typography.Paragraph type="secondary" style={{ marginTop: 24 }}>
              {STEPS[current].title} page — coming soon.
            </Typography.Paragraph>
          )}
        </Content>
      </Layout>
    </ConfigProvider>
  )
}

export default App
