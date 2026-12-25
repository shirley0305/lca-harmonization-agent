import { fileURLToPath } from 'node:url'
import { expect, test } from '@playwright/test'

// 一个研究从头到尾：登录 → 新建 → ① Goal & Scope → ② 导入演示文件、分类、匹配因子 → ③ 审核 → ④ 结果、数据质量、导出。
// 数量是演示文件（data/demo，数字虚构）的；因子来自样例库，分类和匹配来自假 LLM（见 backend/tests/e2e_server.py）。
const DEMO = fileURLToPath(new URL('../../data/demo/demo_security_services.xlsx', import.meta.url))

test('a study goes through all four steps in the browser', async ({ page }) => {
  // 浏览器控制台的报错（包括 React 的警告）都记下来，最后应该一条都没有。
  // 网络请求失败不算：导出前的 409（还有没审核的行）是预期的；CI 里外部字体可能连不上
  const consoleErrors: string[] = []
  page.on('console', (m) => {
    if (m.type() === 'error' && !m.text().startsWith('Failed to load resource')) consoleErrors.push(m.text())
  })
  page.on('pageerror', (e) => consoleErrors.push(e.message))
  await page.goto('/')

  // ---- 登录（NFR-09）：没登录只看到登录页；账号是 e2e_server.py 在临时数据库里建的管理员 ----
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible()
  await page.getByLabel('Email').fill('e2e@example.com')
  await page.getByLabel('Password').fill('e2e-pass-1')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('button', { name: 'Account menu' })).toBeVisible()

  // ---- 还没有研究：Inventory 只提示先建研究，不给导入入口 ----
  await page.getByText('Inventory', { exact: true }).first().click()
  await expect(page.getByText(/Create a project and a datapoint in the side bar/)).toBeVisible()
  await expect(page.getByRole('button', { name: /Import file/ })).toHaveCount(0)

  // ---- 新建 project 和 datapoint（侧栏的研究卡片）；停在 All studies，新建后列表要马上出现它 ----
  await page.getByText('All studies', { exact: true }).first().click()
  await expect(page.getByText(/No datapoints yet/)).toBeVisible()
  await page.getByRole('button', { name: 'Switch study' }).click()
  await page.getByRole('button', { name: '+ New' }).first().click()
  await page.getByLabel('New project name').fill('E2E project')
  await page.getByRole('button', { name: 'Create' }).click()
  await page.getByRole('button', { name: '+ New' }).nth(1).click()
  await page.getByLabel('New datapoint name').fill('E2E contract')
  await page.getByRole('button', { name: 'Create' }).click()
  await expect(page.getByText('E2E contract').first()).toBeVisible()
  // 12/21：新建 datapoint 后直接打开 Inventory（先导入）；回到 All studies，列表里要马上有它
  await expect(page.getByRole('heading', { name: 'Inventory' })).toBeVisible()
  await page.getByText('All studies', { exact: true }).first().click()
  await expect(page.getByRole('main').getByText('E2E contract')).toBeVisible()

  // ---- ① Goal & Scope ----
  await page.getByRole('link', { name: 'Goal & Scope' }).or(page.getByText('Goal & Scope', { exact: true })).first().click()
  await page.getByLabel('Functional unit', { exact: true }).fill('1 m2 secured for one man-day')
  await page.getByLabel('Reference flow amount').fill('1000')
  await page.getByLabel('Unit', { exact: true }).fill('m2*man-day')
  await page.getByLabel('Impact categories', { exact: true }).click()
  await page.getByTitle(/GWP100/).first().click()
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: 'Save goal and scope' }).click()
  await expect(page.getByText(/Saved at/)).toBeVisible()

  // ---- ② Inventory：导入演示文件 → 分类 ----
  await page.getByText('Inventory', { exact: true }).first().click()
  await page.getByRole('button', { name: /Import file/ }).click()
  await page.locator('input[type=file]').setInputFiles(DEMO)
  await page.getByRole('button', { name: /Import activities/ }).click()
  await expect(page.getByText('0/73').first()).toBeVisible()
  // 导入后直接看活动表：预览和导入按钮收起，不会重复导入
  await expect(page.getByRole('heading', { name: 'Activities' })).toBeVisible()
  await expect(page.getByRole('button', { name: /Import activities/ })).toHaveCount(0)
  // 12/16：分类在 Category 列标题上的小菜单里
  await page.locator('thead').getByRole('button', { name: 'Classify activities' }).click()
  await page.getByRole('menuitem', { name: 'Classify activities' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Classify', exact: true }).click() // 确认框
  await expect(page.getByText('73/73').first()).toBeVisible()

  // ---- ③ Match & review：匹配因子，在分流卡里勾选所有 ≥ 90% 的，一次接受 ----
  await page.getByRole('button', { name: 'Continue to Match & review' }).click()
  // 12/16：还没有建议时空白处有匹配按钮；先确认再运行；匹配完列标题旁显示 N/73
  await page.getByRole('button', { name: /Match emission factors/ }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Match', exact: true }).click()
  await expect(page.getByText(/^[1-9]\d*\/73$/).first()).toBeVisible()
  // 12/21 审核分流：表格上方的汇总卡里，“快速确认”一档的 Select 按钮勾选所有 ≥ 90% 的
  await page.getByRole('region', { name: 'Review triage' }).getByRole('button', { name: /^Select (these )?\d+$/ }).click()
  await page.getByRole('button', { name: /Accept suggested factor/ }).click()
  await expect(page.getByText(/Accepted \d+ suggestions?/)).toBeVisible()
  // 因子库里没有合适的：手动录入一个因子（FR-10），存进因子库并选上
  await page.getByRole('button', { name: /^Options for / }).first().click()
  await page.getByRole('button', { name: 'Enter a factor' }).click()
  const entry = page.getByRole('dialog')
  await entry.getByLabel('GWP100').fill('2.5')
  await entry.getByLabel('Source of the value').fill('Supplier carbon footprint report, 2025')
  await entry.getByRole('button', { name: 'Save and use' }).click()
  await expect(page.getByText(/Saved: .+ \(M0001\)/)).toBeVisible()
  await expect(entry).toHaveCount(0)

  // ---- ④ Results：总量和 95% 范围、Reliability（改一个 DQR 分，范围重算）、导出 ----
  await page.getByRole('button', { name: 'Continue to Results' }).click()
  await expect(page.getByTestId('total-per-fu')).not.toHaveText('—')
  await expect(page.getByTestId('total-range')).toBeVisible() // 不确定性分析（FR-34）
  await page.getByText('Reliability', { exact: true }).click()
  await expect(page.getByTestId('uncertainty-range')).toBeVisible()
  await page.locator('tbody tr td a').first().click()
  const drawer = page.getByRole('dialog')
  await drawer.getByLabel('Temporal').getByText('3', { exact: true }).click()
  await drawer.getByLabel('Reason for Temporal').fill('Bill from two years before the study')
  await drawer.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByLabel('edited')).toBeVisible() // 改过的分旁边一个绿色小点

  await page.getByRole('button', { name: 'Export' }).click()
  await page.getByText('Excel', { exact: true }).click()
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Export anyway' }).click() // 还有没审核的行：确认后照样导出
  expect((await download).suggestedFilename()).toMatch(/\.xlsx$/)

  // ---- 研究问答（C1）：侧栏 Ask → 点示例问题 → 回答 + 依据的活动 + 查了哪些工具（测试服务器的假 LLM 按剧本答）----
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  const ask = page.getByRole('dialog', { name: /Ask about this study/ })
  await ask.getByRole('button', { name: 'What are the main hotspots?' }).click()
  await expect(ask.getByText(/The largest contributor is .+ per functional unit/)).toBeVisible()
  await expect(ask.getByText('Based on')).toBeVisible()
  await expect(ask.getByRole('figure', { name: /largest activities/ })).toBeVisible() // 回答下面的小条形图
  await ask.getByRole('button', { name: /How this was found · 1 look-up/ }).click()
  await expect(ask.getByText('Largest contributors')).toBeVisible()
  // 追问（12/11）：带上前一轮问答，回答经 SSE 一段段到达
  await ask.getByLabel('Question').fill('And the second largest?')
  await ask.getByRole('button', { name: /Ask$/ }).click()
  await expect(ask.getByText(/The second largest contributor is .+ per functional unit/)).toBeVisible()
  await ask.getByRole('button', { name: 'New chat' }).click() // 12/25 取代 Start over（对话存在服务器，History 里还能打开）
  await expect(ask.getByText(/contributor is/)).toHaveCount(0)
  await page.keyboard.press('Escape')

  // ---- 管理员：头像菜单 → Manage users；最后退出，回到登录页 ----
  await page.getByRole('button', { name: 'Account menu' }).click()
  await page.getByRole('menuitem', { name: 'Manage users' }).click()
  await expect(page.getByRole('heading', { name: 'Users' })).toBeVisible()
  await expect(page.getByRole('cell', { name: /e2e@example.com/ })).toBeVisible()
  await page.getByRole('button', { name: 'Account menu' }).click()
  await page.getByRole('menuitem', { name: 'Sign out' }).click()
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible()

  expect(consoleErrors).toEqual([])
})
