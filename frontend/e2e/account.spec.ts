import { expect, type Page, test } from '@playwright/test'

// 账号相关的三条路（Week 9，NFR-09）：自己注册、忘记密码 → 邮件里的链接 → 设新密码、管理员加一个审核人。
// 后端是 backend/tests/e2e_server.py：临时数据库里只有一个管理员（e2e@example.com）；重置邮件不真的发，
// 链接记在测试服务器里，用只有它才有的 GET /api/v1/e2e/outbox 读出来。
// 这里不建任何研究：workflow.spec.ts 要先看到“还没有研究”的空列表，两个文件可能同时跑。

const ADMIN = { email: 'e2e@example.com', password: 'e2e-pass-1' }

async function signIn(page: Page, email: string, password: string) {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible()
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Sign in' }).click()
}

async function signOut(page: Page) {
  await page.getByRole('button', { name: 'Account menu' }).click()
  await page.getByRole('menuitem', { name: 'Sign out' }).click()
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible()
}

test('a new researcher signs up, signs out and signs in again', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: 'Create an account' }).click()
  await expect(page.getByRole('heading', { name: 'Create an account' })).toBeVisible()
  await page.getByLabel('Name').fill('Nina New')
  await page.getByLabel('Email').fill('nina@example.com')
  await page.getByLabel('Password', { exact: true }).fill('nina-pass-1')
  await page.getByRole('button', { name: 'Create account' }).click()

  // 注册完直接进入系统；自己注册的账号都是研究员
  const account = page.getByRole('button', { name: 'Account menu' })
  await expect(account).toContainText('Nina New')
  await expect(account).toContainText('Researcher')

  await signOut(page)
  await signIn(page, 'nina@example.com', 'nina-pass-1')
  await expect(account).toContainText('Nina New')
})

test('a forgotten password is reset with the emailed link', async ({ page, request }) => {
  // 先有一个账号（直接调接口注册，不用再走一遍注册页）
  const created = await request.post('/api/v1/auth/signup', {
    data: { name: 'Rosa Reset', email: 'rosa@example.com', password: 'rosa-pass-1' },
  })
  expect(created.status()).toBe(201)

  await page.goto('/')
  await page.getByRole('button', { name: 'Forgot password?' }).click()
  await expect(page.getByRole('heading', { name: 'Reset your password' })).toBeVisible()
  await page.getByLabel('Email').fill('rosa@example.com')
  await page.getByRole('button', { name: 'Send reset link' }).click()
  await expect(page.getByRole('heading', { name: 'Check your email' })).toBeVisible()

  // “打开邮件里的链接”：从测试服务器的发件箱里取
  const sent = await request.get('/api/v1/e2e/outbox?email=rosa@example.com')
  const { link } = (await sent.json()) as { link: string | null }
  expect(link).toContain('?reset=')
  await page.goto(link!)
  await expect(page.getByRole('heading', { name: 'Choose a new password' })).toBeVisible()
  await expect(page.getByText('rosa@example.com')).toBeVisible()
  await page.getByLabel('New password', { exact: true }).fill('rosa-new-2')
  await page.getByRole('button', { name: 'Save and sign in' }).click()
  await expect(page.getByRole('button', { name: 'Account menu' })).toContainText('Rosa Reset')

  // 旧密码不能用了，新密码可以；链接只能用一次
  await signOut(page)
  await signIn(page, 'rosa@example.com', 'rosa-pass-1')
  await expect(page.getByText('Email or password is incorrect.')).toBeVisible()
  await signIn(page, 'rosa@example.com', 'rosa-new-2')
  await expect(page.getByRole('button', { name: 'Account menu' })).toContainText('Rosa Reset')
  await signOut(page)
  await page.goto(link!)
  await expect(page.getByRole('heading', { name: 'This link has expired' })).toBeVisible()
})

test('an admin adds a reviewer, who can read but not change study data', async ({ page, browser }) => {
  // ---- 管理员：Manage users → Add user（角色选 Reviewer）→ 拿到临时密码 ----
  await signIn(page, ADMIN.email, ADMIN.password)
  await page.getByRole('button', { name: 'Account menu' }).click()
  await page.getByRole('menuitem', { name: 'Manage users' }).click()
  await page.getByRole('button', { name: 'Add user' }).click()
  const dialog = page.getByRole('dialog', { name: 'Add user' })
  await dialog.getByLabel('Name').fill('Rex Reviewer')
  await dialog.getByLabel('Email').fill('rex@example.com')
  await dialog.getByLabel('Role').click()
  // 只点下拉列表里的选项：选择框本身显示当前值时也带 title="Reviewer"，按 title 找会找到两个
  await page.locator('.ant-select-item-option[title="Reviewer"]').click()
  await dialog.getByRole('button', { name: 'Create user' }).click()
  const temporary = (await page.getByLabel('Temporary password').innerText()).trim()
  expect(temporary.length).toBeGreaterThanOrEqual(8)
  // exact：侧栏里已完成的步骤叫 “Goal & Scope done”“Inventory done”，不加 exact 会一起匹配上
  await page.getByRole('button', { name: 'Done', exact: true }).click()
  await expect(page.getByRole('cell', { name: 'rex@example.com' })).toBeVisible()

  // ---- 审核人（另一个浏览器，账号互不影响）：第一次登录必须先改临时密码 ----
  const context = await browser.newContext()
  const rex = await context.newPage()
  await signIn(rex, 'rex@example.com', temporary)
  await expect(rex.getByRole('heading', { name: 'Choose a new password' })).toBeVisible()
  // 刚用临时密码登录过：不再要求输一遍
  await expect(rex.getByLabel('Temporary password')).toHaveCount(0)
  await rex.getByLabel('New password', { exact: true }).fill('rex-pass-12')
  await rex.getByLabel('Repeat new password').fill('rex-pass-12')
  await rex.getByRole('button', { name: 'Save and continue' }).click()
  const account = rex.getByRole('button', { name: 'Account menu' })
  await expect(account).toContainText('Rex Reviewer')
  await expect(account).toContainText('Reviewer')

  // 能看，不能改：新建项目的按钮是灰的；后端也拒绝；菜单里没有 Manage users
  // 按钮名不随状态变：已经有研究时这里显示研究名，没有才显示 “Choose a study”
  await rex.getByRole('button', { name: 'Switch study' }).click()
  await expect(rex.getByRole('button', { name: '+ New' }).first()).toBeDisabled()
  const refused = await rex.request.post('/api/v1/projects', { data: { name: 'Not allowed' } })
  expect(refused.status()).toBe(403)
  await account.click()
  await expect(rex.getByRole('menuitem', { name: 'Manage users' })).toHaveCount(0)
  await expect(rex.getByRole('menuitem', { name: 'Sign out' })).toBeVisible()
  await context.close()
})
