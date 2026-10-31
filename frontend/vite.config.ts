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
    include: ['src/**/*.test.{ts,tsx}'], // e2e/ 是 Playwright 的浏览器测试，不由 vitest 跑
    // 测试覆盖率（npm run coverage）：只算 src/ 里的系统代码，不算测试文件和测试工具
    coverage: {
      provider: 'v8',
      include: ['src/**/*.{ts,tsx}'],
      exclude: ['src/**/*.test.{ts,tsx}', 'src/setupTests.ts', 'src/testUtils.ts', 'src/main.tsx'],
      reporter: ['text-summary', 'text'],
      // 需求规格 NFR-12：≥ 70%；低于它命令失败（10/21 实测行覆盖率约 91%）
      thresholds: { lines: 70 },
    },
  },
})
