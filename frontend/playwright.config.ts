import { defineConfig, devices } from '@playwright/test'

// 端到端测试（UI，Week 8）：真的浏览器 + 真的前端 + 真的后端，走完一个研究的四步。
// 后端用 backend/tests/e2e_server.py：全新的临时数据库、样例因子库、不联网的假 LLM（CI 里没有 key、结果要固定）。
// 运行：cd frontend && npx playwright test（第一次先 npx playwright install chromium）
export default defineConfig({
  testDir: './e2e',
  timeout: 120_000,
  expect: { timeout: 20_000 },
  fullyParallel: false, // 一个测试走完整个流程，共用一个后端
  // 所有测试共用同一个后端和数据库 → 必须一个接一个地跑。
  // 不写的话 GitHub 的机器（4 核）会开 2 个 worker，两个文件同时往同一个库里写，互相干扰
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    baseURL: 'http://localhost:5173',
    trace: 'retain-on-failure', // 失败时留下每一步的截图和网络记录，方便查错
    ...devices['Desktop Chrome'],
    viewport: { width: 1440, height: 1000 },
  },
  webServer: [
    {
      command: 'uv run python backend/tests/e2e_server.py',
      cwd: '..',
      url: 'http://127.0.0.1:8000/api/v1/health',
      // 绝不借用本机已经开着的后端：那连的是研究员自己的数据库，测试会往里面写数据。端口被占用就直接报错
      reuseExistingServer: false,
      timeout: 120_000,
    },
    {
      command: 'npm run dev -- --port 5173 --strictPort',
      url: 'http://localhost:5173',
      reuseExistingServer: !process.env.CI,
      timeout: 60_000,
    },
  ],
})
