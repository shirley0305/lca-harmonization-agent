import { useEffect, useState } from 'react'
import { Alert, Button, Checkbox, Form, Input, Spin } from 'antd'
import {
  ApiError,
  changePassword,
  checkResetLink,
  requestPasswordReset,
  resetPassword,
  signIn,
  signUp,
  type User,
} from './api'
import CradleLogo, { FULL_NAME } from './CradleLogo'
import { C, CARD, FONT_DISPLAY } from './theme'
import { passwordProblem } from './user'

// 登录、注册、忘记密码、第一次登录改临时密码的页面（NFR-09）：全页浅灰绿底，中间一张白卡片（10/31 用户确认的效果图）

function AuthCard({
  title,
  subtitle,
  children,
}: {
  title: string
  subtitle?: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <div
      style={{
        minHeight: '100vh',
        background: C.page,
        display: 'grid',
        placeItems: 'center',
        padding: 24,
      }}
    >
      <div style={{ width: '100%', maxWidth: 400 }}>
        <main style={{ ...CARD, padding: '36px 36px 28px' }}>
          <div
            style={{
              display: 'flex',
              justifyContent: 'center',
              marginBottom: 22,
            }}
          >
            <CradleLogo height={34} />
          </div>
          <h1
            style={{
              fontFamily: FONT_DISPLAY,
              fontSize: 24,
              fontWeight: 600,
              color: C.ink,
              margin: 0,
              textAlign: 'center',
            }}
          >
            {title}
          </h1>
          {subtitle ? (
            <p
              style={{
                color: C.muted,
                textAlign: 'center',
                margin: '6px 0 24px',
                fontSize: 14,
              }}
            >
              {subtitle}
            </p>
          ) : (
            <div style={{ height: 22 }} />
          )}
          {children}
        </main>
        <p
          style={{
            color: C.faint,
            textAlign: 'center',
            fontSize: 12,
            marginTop: 16,
            whiteSpace: 'nowrap',
          }}
        >
          {FULL_NAME}
        </p>
      </div>
    </div>
  )
}

// 卡片底部的一行小字 + 链接（“New to CRADLE? Create an account”、“Back to sign in”）
function Footer({ children }: { children: React.ReactNode }) {
  return <p style={{ color: C.muted, fontSize: 13, textAlign: 'center', margin: '18px 0 0' }}>{children}</p>
}

// 看起来像链接的按钮（不跳页面，只换卡片）
function LinkButton({ onClick, children }: { onClick: () => void; children: React.ReactNode }) {
  return (
    <Button type="link" onClick={onClick} style={{ padding: 0, height: 'auto', fontSize: 13, fontWeight: 500 }}>
      {children}
    </Button>
  )
}

function errorText(e: unknown, fallback: string) {
  return e instanceof ApiError ? e.message : fallback
}

export function LoginPage({
  notice,
  allowSignUp,
  initialEmail,
  onSignedIn,
  onSignUp,
  onForgot,
}: {
  notice?: string
  allowSignUp: boolean
  /** 从“忘记密码”页回来时带回填过的邮箱，不用再输一遍 */
  initialEmail?: string
  /** password：刚输入的密码。临时密码登录后马上要改密码，用它就不用再输一遍 */
  onSignedIn: (user: User, password: string) => void
  onSignUp: () => void
  /** 带上已经填的邮箱：忘记密码页直接填好 */
  onForgot: (email?: string) => void
}) {
  const [error, setError] = useState<string>()
  const [busy, setBusy] = useState(false)
  const [form] = Form.useForm<{ email: string; password: string; remember?: boolean }>()

  async function submit(values: { email: string; password: string; remember?: boolean }) {
    setBusy(true)
    setError(undefined)
    try {
      onSignedIn(await signIn(values.email, values.password, !!values.remember), values.password)
    } catch (e) {
      setError(errorText(e, 'Could not sign in.'))
      setBusy(false)
    }
  }

  return (
    <AuthCard title="Sign in" subtitle="Welcome back to CRADLE.">
      {error ? (
        <Alert type="error" showIcon title={error} style={{ marginBottom: 16 }} />
      ) : (
        notice && <Alert type="info" showIcon title={notice} style={{ marginBottom: 16 }} />
      )}
      <Form
        form={form}
        layout="vertical"
        requiredMark={false}
        onFinish={submit}
        disabled={busy}
        initialValues={{ email: initialEmail }}
      >
        <Form.Item label="Email" name="email" rules={[{ required: true, message: 'Enter your email.' }]}>
          <Input placeholder="name@example.com" autoComplete="username" autoFocus />
        </Form.Item>
        {/* “Forgot password?” 放在 Password 标签的右边（常见做法），不放进 label 里，免得读屏把它念成标签 */}
        <div style={{ position: 'relative' }}>
          <span style={{ position: 'absolute', right: 0, top: 3, zIndex: 1 }}>
            <LinkButton onClick={() => onForgot(form.getFieldValue('email'))}>Forgot password?</LinkButton>
          </span>
          <Form.Item label="Password" name="password" rules={[{ required: true, message: 'Enter your password.' }]}>
            <Input.Password autoComplete="current-password" />
          </Form.Item>
        </div>
        <Form.Item name="remember" valuePropName="checked" style={{ marginBottom: 20 }}>
          <Checkbox>Remember me for 7 days</Checkbox>
        </Form.Item>
        <Button type="primary" htmlType="submit" block loading={busy}>
          Sign in
        </Button>
      </Form>
      {allowSignUp && (
        <Footer>
          New to CRADLE? <LinkButton onClick={onSignUp}>Create an account</LinkButton>
        </Footer>
      )}
    </AuthCard>
  )
}

// 新密码只输一次（旁边的眼睛可以看明文核对）；规则和后端一样
function NewPasswordItem({ label = 'Password' }: { label?: string }) {
  return (
    <Form.Item
      label={label}
      name="password"
      extra="At least 8 characters, with letters and numbers"
      rules={[
        { required: true, message: 'Enter a password.' },
        {
          validator: (_, v: string) =>
            v && passwordProblem(v) ? Promise.reject(new Error(passwordProblem(v)!)) : Promise.resolve(),
        },
      ]}
      style={{ marginBottom: 24 }}
    >
      <Input.Password autoComplete="new-password" />
    </Form.Item>
  )
}

export function SignUpPage({ onSignedIn, onSignIn }: { onSignedIn: (user: User) => void; onSignIn: () => void }) {
  const [error, setError] = useState<string>()
  const [busy, setBusy] = useState(false)

  async function submit(v: { name: string; email: string; password: string }) {
    setBusy(true)
    setError(undefined)
    try {
      onSignedIn(await signUp(v.name, v.email, v.password))
    } catch (e) {
      setError(errorText(e, 'Could not create the account.'))
      setBusy(false)
    }
  }

  return (
    <AuthCard title="Create an account" subtitle="You can start a study as soon as it's created.">
      {error && <Alert type="error" showIcon title={error} style={{ marginBottom: 16 }} />}
      <Form layout="vertical" requiredMark={false} onFinish={submit} disabled={busy}>
        <Form.Item label="Name" name="name" rules={[{ required: true, whitespace: true, message: 'Enter your name.' }]}>
          <Input autoComplete="name" autoFocus />
        </Form.Item>
        <Form.Item
          label="Email"
          name="email"
          rules={[{ required: true, type: 'email', message: 'Enter a valid email.' }]}
        >
          <Input placeholder="name@example.com" autoComplete="email" />
        </Form.Item>
        <NewPasswordItem />
        <Button type="primary" htmlType="submit" block loading={busy}>
          Create account
        </Button>
      </Form>
      <Footer>
        Already have an account? <LinkButton onClick={onSignIn}>Sign in</LinkButton>
      </Footer>
    </AuthCard>
  )
}

export function ForgotPasswordPage({
  initialEmail,
  onBack,
}: {
  /** 登录页里已经填的邮箱（点 Forgot password? 时带过来） */
  initialEmail?: string
  /** 回登录页，带上这里的邮箱 */
  onBack: (email?: string) => void
}) {
  const [sentTo, setSentTo] = useState<string>()
  const [error, setError] = useState<string>()
  const [busy, setBusy] = useState(false)
  const [form] = Form.useForm<{ email: string }>()

  async function send(email: string) {
    setBusy(true)
    setError(undefined)
    try {
      await requestPasswordReset(email)
      setSentTo(email.trim())
    } catch (e) {
      setError(errorText(e, 'Could not send the link.'))
    }
    setBusy(false)
  }

  // 发出后：表单换成一段话（不管这个邮箱有没有账号，说法都一样）
  if (sentTo)
    return (
      <AuthCard title="Check your email">
        {error && <Alert type="error" showIcon title={error} style={{ marginBottom: 16 }} />}
        <p style={{ color: C.soft, fontSize: 14, lineHeight: 1.6, textAlign: 'center', margin: '0 0 22px' }}>
          If an account uses <b style={{ color: C.ink }}>{sentTo}</b>, we&apos;ve sent it a link to reset the password.
          The link works for 30 minutes.
        </p>
        <Button block onClick={() => onBack(sentTo)}>
          Back to sign in
        </Button>
        <Footer>
          Didn&apos;t get it? Check spam, or{' '}
          <LinkButton onClick={() => send(sentTo)}>{busy ? 'sending…' : 'send it again'}</LinkButton>
        </Footer>
      </AuthCard>
    )

  return (
    <AuthCard
      title="Reset your password"
      subtitle="Enter your email and we'll send you a link to choose a new password."
    >
      {error && <Alert type="error" showIcon title={error} style={{ marginBottom: 16 }} />}
      <Form
        form={form}
        layout="vertical"
        requiredMark={false}
        onFinish={(v: { email: string }) => send(v.email)}
        disabled={busy}
        initialValues={{ email: initialEmail }}
      >
        <Form.Item
          label="Email"
          name="email"
          rules={[{ required: true, type: 'email', message: 'Enter a valid email.' }]}
          style={{ marginBottom: 24 }}
        >
          <Input placeholder="name@example.com" autoComplete="email" autoFocus />
        </Form.Item>
        <Button type="primary" htmlType="submit" block loading={busy}>
          Send reset link
        </Button>
      </Form>
      <Footer>
        <LinkButton onClick={() => onBack(form.getFieldValue('email'))}>Back to sign in</LinkButton>
      </Footer>
    </AuthCard>
  )
}

// 点邮件里的链接打开：先核对链接；有效 → 设新密码（保存后直接登录）；过期或用过 → 让再发一个
export function ResetPasswordPage({
  token,
  onSignedIn,
  onBack,
  onForgot,
}: {
  token: string
  onSignedIn: (user: User) => void
  onBack: () => void
  onForgot: () => void
}) {
  const [email, setEmail] = useState<string | null>() // undefined = 还在核对；null = 链接失效
  const [error, setError] = useState<string>()
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    checkResetLink(token)
      .then((r) => setEmail(r.email))
      .catch(() => setEmail(null))
  }, [token])

  async function submit(v: { password: string }) {
    setBusy(true)
    setError(undefined)
    try {
      onSignedIn(await resetPassword(token, v.password))
    } catch (e) {
      if (e instanceof ApiError && e.code === 'reset_link_invalid') setEmail(null)
      else setError(errorText(e, 'Could not save the password.'))
      setBusy(false)
    }
  }

  if (email === undefined)
    return (
      <AuthCard title="Choose a new password">
        <div style={{ display: 'grid', placeItems: 'center', padding: 24 }}>
          <Spin />
        </div>
      </AuthCard>
    )
  if (email === null)
    return (
      <AuthCard title="This link has expired">
        <Alert
          type="warning"
          showIcon
          title="Reset links work for 30 minutes and only once."
          style={{ marginBottom: 22 }}
        />
        <Button type="primary" block onClick={onForgot}>
          Send a new link
        </Button>
        <Footer>
          <LinkButton onClick={onBack}>Back to sign in</LinkButton>
        </Footer>
      </AuthCard>
    )
  return (
    <AuthCard
      title="Choose a new password"
      subtitle={
        <>
          For <b style={{ color: C.soft }}>{email}</b>
        </>
      }
    >
      {error && <Alert type="error" showIcon title={error} style={{ marginBottom: 16 }} />}
      <Form layout="vertical" requiredMark={false} onFinish={submit} disabled={busy}>
        <NewPasswordItem label="New password" />
        <Button type="primary" htmlType="submit" block loading={busy}>
          Save and sign in
        </Button>
      </Form>
    </AuthCard>
  )
}

// 改密码的三个输入框（第一次登录的页面和头像菜单里的对话框共用）
export function PasswordFields({
  currentLabel = 'Current password',
  askCurrent = true,
}: {
  currentLabel?: string
  /** false：不显示“当前密码”一栏（刚登录时已经输过，由调用方自己带上） */
  askCurrent?: boolean
}) {
  return (
    <>
      {askCurrent && (
        <Form.Item
          label={currentLabel}
          name="current"
          rules={[{ required: true, message: 'Enter the current password.' }]}
        >
          <Input.Password autoComplete="current-password" />
        </Form.Item>
      )}
      <Form.Item
        label="New password"
        name="next"
        extra="At least 8 characters, with letters and numbers"
        rules={[
          { required: true, message: 'Enter a new password.' },
          {
            validator: (_, v: string) =>
              v && passwordProblem(v) ? Promise.reject(new Error(passwordProblem(v)!)) : Promise.resolve(),
          },
        ]}
      >
        <Input.Password autoComplete="new-password" />
      </Form.Item>
      <Form.Item
        label="Repeat new password"
        name="repeat"
        dependencies={['next']}
        rules={[
          { required: true, message: 'Repeat the new password.' },
          ({ getFieldValue }) => ({
            validator: (_, v: string) =>
              !v || v === getFieldValue('next')
                ? Promise.resolve()
                : Promise.reject(new Error('The passwords do not match.')),
          }),
        ]}
      >
        <Input.Password autoComplete="new-password" />
      </Form.Item>
    </>
  )
}

export type PasswordValues = { current: string; next: string; repeat: string }

export function NewPasswordPage({
  user,
  typedPassword,
  onChanged,
  onSignOut,
}: {
  user: User
  /** 刚才登录时输入的临时密码（只在内存里）。有它就不再让人输一遍；
   *  刷新页面后就没有了（还是登录着），那时才显示 Temporary password 一栏 */
  typedPassword?: string
  onChanged: (user: User) => void
  onSignOut: () => void
}) {
  const [error, setError] = useState<string>()
  const [busy, setBusy] = useState(false)
  const [askCurrent, setAskCurrent] = useState(!typedPassword)

  async function submit(values: PasswordValues) {
    setBusy(true)
    setError(undefined)
    try {
      onChanged(await changePassword(askCurrent ? values.current : typedPassword!, values.next))
    } catch (e) {
      setError(errorText(e, 'Could not change the password.'))
      setAskCurrent(true) // 万一带过去的不对，让人自己输
      setBusy(false)
    }
  }

  return (
    <AuthCard
      title="Choose a new password"
      subtitle={`Welcome, ${user.name}. Replace the temporary password before you start.`}
    >
      {error && <Alert type="error" showIcon title={error} style={{ marginBottom: 16 }} />}
      <Form layout="vertical" requiredMark={false} onFinish={submit} disabled={busy}>
        <PasswordFields currentLabel="Temporary password" askCurrent={askCurrent} />
        <Button type="primary" htmlType="submit" block loading={busy} style={{ marginTop: 4 }}>
          Save and continue
        </Button>
      </Form>
      <div style={{ textAlign: 'center', marginTop: 14 }}>
        <Button type="link" onClick={onSignOut}>
          Sign out
        </Button>
      </div>
    </AuthCard>
  )
}
