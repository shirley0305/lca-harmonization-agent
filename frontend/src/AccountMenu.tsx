import { useState } from 'react'
import { Alert, Dropdown, Form, Modal, Typography } from 'antd'
import { ApiError, changePassword, ROLE_LABELS } from './api'
import { PasswordFields, type PasswordValues } from './AuthPages'
import Icon, { type IconName } from './Icon'
import { C } from './theme'
import { initials, useUser } from './user'

// 账号（10/31 效果图）：侧栏左下角一行——头像 + 姓名 + 角色，点开往上弹出菜单：邮箱；管理员多一项 Manage users，
// 然后 Change password；细线隔开 Sign out（和 Slack、Linear、Notion 一样放左下角，顶栏就不需要了）

const ITEM: React.CSSProperties = {
  width: '100%',
  display: 'flex',
  alignItems: 'center',
  gap: 10,
  textAlign: 'left',
  border: 0,
  background: 'none',
  padding: '8px 10px',
  borderRadius: 8,
  cursor: 'pointer',
  fontFamily: 'inherit',
  fontSize: 14,
  color: C.soft,
}

function Avatar({ name, size }: { name: string; size: number }) {
  return (
    <span
      style={{
        width: size,
        height: size,
        borderRadius: '50%',
        background: C.pine,
        color: '#fff',
        fontSize: size * 0.36,
        fontWeight: 600,
        display: 'grid',
        placeItems: 'center',
        flex: 'none',
      }}
    >
      {initials(name)}
    </span>
  )
}

function MenuItem({ icon, onClick, children }: { icon: IconName; onClick: () => void; children: React.ReactNode }) {
  return (
    <button type="button" role="menuitem" className="cradle-nav" style={ITEM} onClick={onClick}>
      <span style={{ color: C.muted }}>
        <Icon name={icon} size={16} stroke={1.8} />
      </span>
      {children}
    </button>
  )
}

const DIVIDER = <div style={{ height: 1, background: C.lineSoft, margin: '4px 4px' }} />

export default function AccountMenu({ onManageUsers }: { onManageUsers: () => void }) {
  const { user, signOut } = useUser()
  const [open, setOpen] = useState(false)
  const [passwordOpen, setPasswordOpen] = useState(false)
  const pick = (action: () => void) => () => {
    setOpen(false)
    action()
  }

  return (
    <>
      <Dropdown
        open={open}
        onOpenChange={setOpen}
        trigger={['click']}
        placement="topLeft"
        popupRender={() => (
          <div
            role="menu"
            aria-label="Account"
            style={{
              background: C.surface,
              borderRadius: 12,
              boxShadow: '0 0 0 1px rgba(20,32,26,.06), 0 12px 32px -8px rgba(20,32,26,.22)',
              boxSizing: 'border-box',
              width: 'calc(clamp(240px, 17vw, 296px) - 32px)', // 和侧栏里这一行一样宽（侧栏宽度 − 左右各 16 内边距）
              padding: 6,
            }}
          >
            {/* 姓名和角色已经在侧栏那一行上，这里只写邮箱 */}
            {/* 12/16：太长被截断时悬停看全文（只在截断时出现，放右边不压住菜单） */}
            <div style={{ padding: '8px 10px 10px', minWidth: 0 }}>
              <Typography.Text
                ellipsis={{ tooltip: { title: user.email, placement: 'right' } }}
                style={{ display: 'block', fontSize: 12.5, color: C.muted }}
              >
                {user.email}
              </Typography.Text>
            </div>
            <div style={{ height: 1, background: C.lineSoft, margin: '0 4px 4px' }} />
            {user.role === 'admin' && (
              <MenuItem icon="users" onClick={pick(onManageUsers)}>
                Manage users
              </MenuItem>
            )}
            <MenuItem icon="key" onClick={pick(() => setPasswordOpen(true))}>
              Change password
            </MenuItem>
            {DIVIDER}
            <MenuItem icon="signOut" onClick={pick(signOut)}>
              Sign out
            </MenuItem>
          </div>
        )}
      >
        {/* 不用 title：浏览器自带的悬停提示会压在菜单上 */}
        <button
          type="button"
          aria-label="Account menu"
          className="cradle-nav"
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 10,
            width: '100%',
            border: 0,
            borderRadius: 10,
            background: open ? C.leafTint : 'transparent',
            padding: '8px 10px',
            cursor: 'pointer',
            fontFamily: 'inherit',
            textAlign: 'left',
          }}
        >
          <Avatar name={user.name} size={32} />
          <span style={{ flex: 1, minWidth: 0, lineHeight: 1.3 }}>
            {/* 12/16：名字被截断时悬停看全名；菜单打开时不出提示，免得压在菜单上 */}
            <Typography.Text
              ellipsis={{ tooltip: { title: user.name, placement: 'right', ...(open ? { open: false } : {}) } }}
              style={{ display: 'block', fontSize: 14, fontWeight: 600, color: C.ink }}
            >
              {user.name}
            </Typography.Text>
            <span style={{ display: 'block', fontSize: 12, color: C.muted }}>{ROLE_LABELS[user.role]}</span>
          </span>
          {/* 向上的小箭头：菜单往上弹出 */}
          <span style={{ color: C.muted, transform: 'rotate(180deg)', display: 'flex' }}>
            <Icon name="chevron" size={16} stroke={1.8} />
          </span>
        </button>
      </Dropdown>
      {passwordOpen && <ChangePasswordModal onClose={() => setPasswordOpen(false)} />}
    </>
  )
}

function ChangePasswordModal({ onClose }: { onClose: () => void }) {
  const { updated } = useUser()
  const [form] = Form.useForm<PasswordValues>()
  const [error, setError] = useState<string>()
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState(false)

  async function submit(values: PasswordValues) {
    setBusy(true)
    setError(undefined)
    try {
      updated(await changePassword(values.current, values.next))
      setDone(true)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not change the password.')
      setBusy(false)
    }
  }

  return (
    <Modal
      open
      title="Change password"
      okText={done ? 'Done' : 'Change password'}
      onOk={() => (done ? onClose() : form.submit())}
      onCancel={onClose}
      cancelButtonProps={{ style: done ? { display: 'none' } : undefined }}
      confirmLoading={busy}
      width={420}
      destroyOnHidden
    >
      {done ? (
        <Alert
          type="success"
          showIcon
          title="Password changed. Other browsers where you were signed in are signed out."
          style={{ margin: '12px 0' }}
        />
      ) : (
        <>
          {error && <Alert type="error" showIcon title={error} style={{ margin: '12px 0' }} />}
          <Form form={form} layout="vertical" requiredMark={false} onFinish={submit} style={{ marginTop: 12 }}>
            <PasswordFields />
          </Form>
        </>
      )}
    </Modal>
  )
}
