import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { User } from './api'
import { SIGNED_OUT_EVENT } from './api'
import AccountMenu from './AccountMenu'
import AuthGate from './AuthGate'
import UsersPage from './UsersPage'
import { fakeBackend } from './testUtils'
import { EditorOnly } from './ui'
import { UserContext } from './user'

afterEach(() => {
  vi.unstubAllGlobals()
})

const rita: User = {
  id: 2,
  name: 'Rita Researcher',
  email: 'rita@example.com',
  role: 'researcher',
  must_change_password: false,
  is_active: true,
  last_login_at: null,
}
const ada: User = { ...rita, id: 1, name: 'Ada Admin', email: 'admin@example.com', role: 'admin' }
const rex: User = { ...rita, id: 3, name: 'Rex Reviewer', email: 'rex@example.com', role: 'reviewer' }

function withUser(user: User, ui: React.ReactNode, signOut = () => {}) {
  return render(<UserContext.Provider value={{ user, signOut, updated: () => {} }}>{ui}</UserContext.Provider>)
}

describe('AuthGate', () => {
  it('shows the sign-in page when nobody is signed in, then the app after signing in', async () => {
    const calls = fakeBackend({
      'GET /api/v1/auth/me': () => ({ status: 401, body: { code: 'not_signed_in', message: 'Sign in.' } }),
      'POST /api/v1/auth/login': rita,
    })
    render(
      <AuthGate>
        <p>The app</p>
      </AuthGate>,
    )
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(screen.queryByText('The app')).not.toBeInTheDocument()
    // 刚打开时没登录不是“过期”：不显示 Your session has ended
    expect(screen.queryByText(/Your session has ended/)).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'rita@example.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'secret123' } })
    fireEvent.click(screen.getByLabelText('Remember me for 7 days'))
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByText('The app')).toBeInTheDocument()
    expect(calls.find((c) => c.url === '/api/v1/auth/login')?.body).toEqual({
      email: 'rita@example.com',
      password: 'secret123',
      remember: true,
    })
  })

  it('shows the error from the backend when signing in fails', async () => {
    fakeBackend({
      'GET /api/v1/auth/me': () => ({ status: 401, body: { code: 'not_signed_in', message: 'x' } }),
      'POST /api/v1/auth/login': () => ({
        status: 401,
        body: { code: 'wrong_credentials', message: 'Email or password is incorrect.' },
      }),
    })
    render(<AuthGate>app</AuthGate>)
    fireEvent.change(await screen.findByLabelText('Email'), { target: { value: 'rita@example.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'wrong' } })
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByText('Email or password is incorrect.')).toBeInTheDocument()
    // 没开放注册（接口说不行）时不显示 Create an account
    expect(screen.queryByText('Create an account')).not.toBeInTheDocument()
  })

  it('asks for a new password before anything else when the password is temporary', async () => {
    const calls = fakeBackend({
      'GET /api/v1/auth/me': { ...rita, must_change_password: true },
      'POST /api/v1/auth/password': rita,
    })
    render(
      <AuthGate>
        <p>The app</p>
      </AuthGate>,
    )
    expect(await screen.findByRole('heading', { name: 'Choose a new password' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Temporary password'), { target: { value: 'Temp1234abcd' } })
    fireEvent.change(screen.getByLabelText('New password'), { target: { value: 'short' } })
    fireEvent.change(screen.getByLabelText('Repeat new password'), { target: { value: 'short' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save and continue' }))
    expect(await screen.findByText('Use at least 8 characters.')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('New password'), { target: { value: 'ritapass1' } })
    fireEvent.change(screen.getByLabelText('Repeat new password'), { target: { value: 'ritapass1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save and continue' }))
    expect(await screen.findByText('The app')).toBeInTheDocument()
    expect(calls.find((c) => c.url === '/api/v1/auth/password')?.body).toEqual({
      current_password: 'Temp1234abcd',
      new_password: 'ritapass1',
    })
  })

  it('does not ask for the temporary password again right after signing in with it', async () => {
    const calls = fakeBackend({
      'GET /api/v1/auth/me': () => ({ status: 401, body: { code: 'not_signed_in', message: 'x' } }),
      'POST /api/v1/auth/login': { ...rita, must_change_password: true },
      'POST /api/v1/auth/password': rita,
    })
    render(<AuthGate>The app</AuthGate>)
    fireEvent.change(await screen.findByLabelText('Email'), { target: { value: 'rita@example.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'Temp1234abcd' } })
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByRole('heading', { name: 'Choose a new password' })).toBeInTheDocument()
    expect(screen.queryByLabelText('Temporary password')).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('New password'), { target: { value: 'ritapass1' } })
    fireEvent.change(screen.getByLabelText('Repeat new password'), { target: { value: 'ritapass1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save and continue' }))
    expect(await screen.findByText('The app')).toBeInTheDocument()
    expect(calls.find((c) => c.url === '/api/v1/auth/password')?.body).toEqual({
      current_password: 'Temp1234abcd',
      new_password: 'ritapass1',
    })
  })

  it('goes back to the sign-in page with a note when the session ends', async () => {
    fakeBackend({ 'GET /api/v1/auth/me': rita })
    render(
      <AuthGate>
        <p>The app</p>
      </AuthGate>,
    )
    expect(await screen.findByText('The app')).toBeInTheDocument()
    act(() => {
      window.dispatchEvent(new Event(SIGNED_OUT_EVENT))
    })
    expect(await screen.findByText('Your session has ended. Please sign in again.')).toBeInTheDocument()
  })
})

describe('Sign up and forgot password', () => {
  const notSignedIn = () => ({ status: 401, body: { code: 'not_signed_in', message: 'x' } })

  it('creates an account from the sign-in page and goes straight in', async () => {
    const calls = fakeBackend({
      'GET /api/v1/auth/me': notSignedIn,
      'GET /api/v1/auth/options': { allow_sign_up: true },
      'POST /api/v1/auth/signup': { ...rita, name: 'Nina New', email: 'nina@example.com' },
    })
    render(
      <AuthGate>
        <p>The app</p>
      </AuthGate>,
    )
    fireEvent.click(await screen.findByRole('button', { name: 'Create an account' }))
    expect(screen.getByRole('heading', { name: 'Create an account' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Nina New' } })
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'nina@example.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: '12345678' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }))
    expect(await screen.findByText('Use both letters and numbers.')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'ninapass1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }))
    expect(await screen.findByText('The app')).toBeInTheDocument()
    expect(calls.find((c) => c.url === '/api/v1/auth/signup')?.body).toEqual({
      name: 'Nina New',
      email: 'nina@example.com',
      password: 'ninapass1',
    })
  })

  it('sends a reset link and then says to check the email', async () => {
    const calls = fakeBackend({
      'GET /api/v1/auth/me': notSignedIn,
      'POST /api/v1/auth/forgot': { sent: true },
    })
    render(<AuthGate>app</AuthGate>)
    fireEvent.click(await screen.findByRole('button', { name: 'Forgot password?' }))
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'rita@example.com' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send reset link' }))
    expect(await screen.findByRole('heading', { name: 'Check your email' })).toBeInTheDocument()
    expect(screen.getByText('rita@example.com')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'send it again' }))
    await waitFor(() => expect(calls.filter((c) => c.url === '/api/v1/auth/forgot')).toHaveLength(2))
    fireEvent.click(screen.getByRole('button', { name: 'Back to sign in' }))
    expect(screen.getByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
  })

  it('carries the email typed on the sign-in page to the reset page and back', async () => {
    const calls = fakeBackend({
      'GET /api/v1/auth/me': notSignedIn,
      'POST /api/v1/auth/forgot': { sent: true },
    })
    render(<AuthGate>app</AuthGate>)
    fireEvent.change(await screen.findByLabelText('Email'), { target: { value: ' rita@example.com ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Forgot password?' }))
    expect(await screen.findByRole('heading', { name: 'Reset your password' })).toBeInTheDocument()
    expect(screen.getByLabelText('Email')).toHaveValue('rita@example.com')
    fireEvent.click(screen.getByRole('button', { name: 'Send reset link' }))
    expect(await screen.findByRole('heading', { name: 'Check your email' })).toBeInTheDocument()
    expect(calls.find((c) => c.url === '/api/v1/auth/forgot')?.body).toEqual({ email: 'rita@example.com' })
    fireEvent.click(screen.getByRole('button', { name: 'Back to sign in' }))
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(screen.getByLabelText('Email')).toHaveValue('rita@example.com')
  })

  it('opens the reset link from the email, saves the new password and signs in', async () => {
    window.history.replaceState(null, '', '/?reset=tok123')
    const calls = fakeBackend({
      'GET /api/v1/auth/me': notSignedIn,
      'POST /api/v1/auth/reset/check': { email: 'rita@example.com' },
      'POST /api/v1/auth/reset': rita,
    })
    render(
      <AuthGate>
        <p>The app</p>
      </AuthGate>,
    )
    expect(await screen.findByText('rita@example.com')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('New password'), { target: { value: 'ritanew22' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save and sign in' }))
    expect(await screen.findByText('The app')).toBeInTheDocument()
    expect(calls.find((c) => c.url === '/api/v1/auth/reset')?.body).toEqual({
      token: 'tok123',
      new_password: 'ritanew22',
    })
    expect(window.location.search).toBe('') // 链接从地址栏去掉了
  })

  it('says when the reset link has expired and offers a new one', async () => {
    window.history.replaceState(null, '', '/?reset=old')
    fakeBackend({
      'GET /api/v1/auth/me': notSignedIn,
      'POST /api/v1/auth/reset/check': () => ({
        status: 400,
        body: { code: 'reset_link_invalid', message: 'This link has expired or was already used.' },
      }),
    })
    render(<AuthGate>app</AuthGate>)
    expect(await screen.findByRole('heading', { name: 'This link has expired' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Send a new link' }))
    expect(screen.getByRole('heading', { name: 'Reset your password' })).toBeInTheDocument()
    expect(window.location.search).toBe('')
  })
})

describe('AccountMenu', () => {
  it('shows who is signed in, and Manage users only to admins', async () => {
    const onManage = vi.fn()
    const signOut = vi.fn()
    withUser(ada, <AccountMenu onManageUsers={onManage} />, signOut)
    fireEvent.click(screen.getByRole('button', { name: 'Account menu' }))
    const menu = await screen.findByRole('menu', { name: 'Account' })
    expect(within(menu).getByText('admin@example.com')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Account menu' })).toHaveTextContent('Ada AdminAdmin') // 姓名和角色在侧栏那一行上
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Manage users' }))
    expect(onManage).toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Account menu' }))
    fireEvent.click(within(await screen.findByRole('menu')).getByRole('menuitem', { name: 'Sign out' }))
    expect(signOut).toHaveBeenCalled()
  })

  it('has no Manage users for researchers, and changes the password in a dialog', async () => {
    const calls = fakeBackend({ 'POST /api/v1/auth/password': rita })
    withUser(rita, <AccountMenu onManageUsers={() => {}} />)
    fireEvent.click(screen.getByRole('button', { name: 'Account menu' }))
    const menu = await screen.findByRole('menu')
    expect(within(menu).queryByText('Manage users')).not.toBeInTheDocument()
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Change password' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.change(within(dialog).getByLabelText('Current password'), { target: { value: 'secret123' } })
    fireEvent.change(within(dialog).getByLabelText('New password'), { target: { value: 'newpass99' } })
    fireEvent.change(within(dialog).getByLabelText('Repeat new password'), { target: { value: 'newpass98' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Change password' }))
    expect(await within(dialog).findByText('The passwords do not match.')).toBeInTheDocument()
    fireEvent.change(within(dialog).getByLabelText('Repeat new password'), { target: { value: 'newpass99' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Change password' }))
    expect(await within(dialog).findByText(/Password changed/)).toBeInTheDocument()
    expect(calls.some((c) => c.url === '/api/v1/auth/password')).toBe(true)
  })
})

describe('UsersPage', () => {
  it('lists users, adds one and shows the temporary password once', async () => {
    const calls = fakeBackend({
      'GET /api/v1/users': [ada, rex, { ...rita, must_change_password: true }],
      'POST /api/v1/users': {
        user: { ...rita, name: 'Nina New', email: 'nina@example.com' },
        temporary_password: 'Tmp9abcDEF23',
      },
    })
    withUser(ada, <UsersPage />)
    expect(await screen.findByText('Rex Reviewer')).toBeInTheDocument()
    expect(screen.getByText('(you)')).toBeInTheDocument()
    expect(screen.getByText('Must change password')).toBeInTheDocument()
    // 自己那一行不能改角色、不能停用
    expect(screen.getByLabelText('Role of Ada Admin').closest('.ant-select')).toHaveClass('ant-select-disabled')
    expect(screen.getAllByRole('button', { name: 'Disable' })).toHaveLength(2)

    fireEvent.click(screen.getByRole('button', { name: 'Add user' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.change(within(dialog).getByLabelText('Name'), { target: { value: 'Nina New' } })
    fireEvent.change(within(dialog).getByLabelText('Email'), { target: { value: 'nina@example.com' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create user' }))
    expect(await screen.findByText('Tmp9abcDEF23')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'POST' && c.url === '/api/v1/users')?.body).toEqual({
      name: 'Nina New',
      email: 'nina@example.com',
      role: 'researcher',
    })
  })
})

describe('UsersPage rename', () => {
  it('renames a user, and the account menu follows when it is yourself', async () => {
    const calls = fakeBackend({
      'GET /api/v1/users': [{ ...ada, name: 'admin' }],
      'PATCH /api/v1/users/1': { ...ada, name: 'Wang Songyu' },
    })
    const updated = vi.fn()
    render(
      <UserContext.Provider value={{ user: { ...ada, name: 'admin' }, signOut: () => {}, updated }}>
        <UsersPage />
      </UserContext.Provider>,
    )
    await screen.findByText('(you)')
    fireEvent.click(screen.getByRole('button', { name: 'Rename' }))
    const box = screen.getByRole('textbox')
    fireEvent.change(box, { target: { value: 'Wang Songyu' } })
    fireEvent.blur(box) // 离开输入框 = 保存（按回车也一样）
    await waitFor(() => expect(updated).toHaveBeenCalledWith(expect.objectContaining({ name: 'Wang Songyu' })))
    expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ name: 'Wang Songyu' })
  })
})

describe('EditorOnly', () => {
  it('greys out editing buttons for reviewers and leaves them alone for researchers', () => {
    const { unmount } = withUser(
      rex,
      <EditorOnly>
        <button type="button">Import file</button>
      </EditorOnly>,
    )
    expect(screen.getByRole('button', { name: 'Import file' })).toBeDisabled()
    unmount()
    withUser(
      rita,
      <EditorOnly>
        <button type="button">Import file</button>
      </EditorOnly>,
    )
    expect(screen.getByRole('button', { name: 'Import file' })).toBeEnabled()
  })
})

describe('App with a reviewer', () => {
  it('waits for the backend before showing anything', async () => {
    fakeBackend({ 'GET /api/v1/auth/me': rex })
    render(<AuthGate>ready</AuthGate>)
    await waitFor(() => expect(screen.getByText('ready')).toBeInTheDocument())
  })
})
