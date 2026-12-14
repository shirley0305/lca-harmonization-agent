import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ConfigProvider, Spin } from 'antd'
import { getAuthOptions, getMe, SIGNED_OUT_EVENT, signOut as callSignOut, type User } from './api'
import { ForgotPasswordPage, LoginPage, NewPasswordPage, ResetPasswordPage, SignUpPage } from './AuthPages'
import { antdTheme, C } from './theme'
import { UserContext } from './user'

// 登录门卫（NFR-09）：打开页面先问后端“我是谁”（GET /auth/me）
// - 没登录 / 登录过期 → 登录页（可以换成注册、忘记密码）
// - 地址里有 ?reset=…（点了邮件里的重置链接）→ 设新密码
// - 管理员给的临时密码还没改 → 先改密码
// - 都好了 → 显示系统，并把当前用户放进 UserContext（头像菜单、权限都从这里读）
type View = 'login' | 'signup' | 'forgot'

// 邮件里的链接是 页面地址/?reset=token
function resetTokenInUrl() {
  return new URLSearchParams(window.location.search).get('reset') ?? undefined
}

export default function AuthGate({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null | undefined>(undefined) // undefined = 还在问
  const [notice, setNotice] = useState<string>()
  const [view, setView] = useState<View>('login')
  // 登录页和忘记密码页共用填过的邮箱：从一页去另一页不用再输一遍
  const [email, setEmail] = useState<string>()
  // 用临时密码登录后马上要改密码：记住刚输入的临时密码（只在内存里，改完就清掉），不用再输一遍
  const [tempPassword, setTempPassword] = useState<string>()
  const [allowSignUp, setAllowSignUp] = useState(false)
  const [resetToken, setResetToken] = useState(resetTokenInUrl)
  const signedIn = useRef(false)
  useEffect(() => {
    signedIn.current = !!user
  }, [user])

  useEffect(() => {
    getMe()
      .then(setUser)
      .catch(() => setUser(null))
    // 后端还没起来时问不到：每 5 秒再问一次，起来后“Create an account”自己出现，不用刷新页面
    let retry: ReturnType<typeof setTimeout> | undefined
    const loadOptions = () =>
      getAuthOptions()
        .then((o) => setAllowSignUp(o.allow_sign_up))
        .catch(() => {
          setAllowSignUp(false)
          retry = setTimeout(loadOptions, 5000)
        })
    loadOptions()
    // 任何接口回 401（登录过期、在别处改了密码、被停用）→ 回登录页并说明原因
    // （刚打开页面时 /auth/me 的 401 只是“还没登录”，不显示这句）
    const onSignedOut = () => {
      if (!signedIn.current) return
      setUser(null)
      setNotice('Your session has ended. Please sign in again.')
    }
    window.addEventListener(SIGNED_OUT_EVENT, onSignedOut)
    return () => {
      clearTimeout(retry)
      window.removeEventListener(SIGNED_OUT_EVENT, onSignedOut)
    }
  }, [])

  const signOut = useCallback(() => {
    callSignOut()
    setTempPassword(undefined)
    setUser(null)
    setNotice(undefined)
    setView('login')
  }, [])

  // 离开重置链接（设好了密码、或回登录页）：把 ?reset=… 从地址栏去掉，刷新页面不会再打开它
  const leaveResetLink = useCallback((next?: View) => {
    window.history.replaceState(null, '', window.location.pathname)
    setResetToken(undefined)
    if (next) setView(next)
  }, [])
  const signedInFromReset = useCallback(
    (u: User) => {
      leaveResetLink('login')
      setUser(u)
    },
    [leaveResetLink],
  )

  const state = useMemo(() => (user ? { user, signOut, updated: setUser } : null), [user, signOut])

  if (resetToken)
    return (
      <ConfigProvider theme={antdTheme}>
        <ResetPasswordPage
          token={resetToken}
          onSignedIn={signedInFromReset}
          onBack={() => leaveResetLink('login')}
          onForgot={() => leaveResetLink('forgot')}
        />
      </ConfigProvider>
    )
  if (user === undefined)
    return (
      <div
        style={{
          minHeight: '100vh',
          background: C.page,
          display: 'grid',
          placeItems: 'center',
        }}
      >
        <ConfigProvider theme={antdTheme}>
          <Spin />
        </ConfigProvider>
      </div>
    )
  if (!state || !user)
    return (
      <ConfigProvider theme={antdTheme}>
        {view === 'signup' && allowSignUp ? (
          <SignUpPage onSignedIn={setUser} onSignIn={() => setView('login')} />
        ) : view === 'forgot' ? (
          <ForgotPasswordPage
            initialEmail={email}
            onBack={(e) => {
              setEmail(e?.trim() || undefined)
              setView('login')
            }}
          />
        ) : (
          <LoginPage
            notice={notice}
            allowSignUp={allowSignUp}
            onSignedIn={(u, password) => {
              setTempPassword(u.must_change_password ? password : undefined)
              setUser(u)
            }}
            onSignUp={() => setView('signup')}
            initialEmail={email}
            onForgot={(e) => {
              setEmail(e?.trim() || undefined)
              setView('forgot')
            }}
          />
        )}
      </ConfigProvider>
    )
  if (user.must_change_password)
    return (
      <ConfigProvider theme={antdTheme}>
        <NewPasswordPage
          user={user}
          typedPassword={tempPassword}
          onChanged={(u) => {
            setTempPassword(undefined)
            setUser(u)
          }}
          onSignOut={signOut}
        />
      </ConfigProvider>
    )
  return <UserContext.Provider value={state}>{children}</UserContext.Provider>
}
