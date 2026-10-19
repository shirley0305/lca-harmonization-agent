/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    // 开发时，把 /api 开头的请求转给本机的 FastAPI 后端（端口 8000）
    // 这样前端代码只写 /api/v1/...，不用写死后端地址
    proxy: {
      '/api': 'http://127.0.0.1:8000',
    },
  },
  test: {
    environment: 'jsdom', // 在模拟的浏览器环境里跑测试
    setupFiles: './src/setupTests.ts',
  },
})
