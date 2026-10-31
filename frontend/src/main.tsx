import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App.tsx'
import AuthGate from './AuthGate.tsx'

// 把 App 组件渲染到 index.html 里 id="root" 的那个 <div> 上；先过登录门卫（AuthGate.tsx）
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <AuthGate>
      <App />
    </AuthGate>
  </StrictMode>,
)
