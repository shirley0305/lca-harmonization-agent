import { useCallback, useEffect, useState } from 'react'
import { Alert, Button, Form, Input, Modal, Popconfirm, Select, Table, Tag, Typography } from 'antd'
import {
  addUser,
  ApiError,
  listUsers,
  resetUserPassword,
  ROLE_LABELS,
  updateUser,
  type NewPassword,
  type Role,
  type User,
} from './api'
import { whenText } from './format'
import { C, FONT_MONO } from './theme'
import { Card, PageHeader } from './ui'
import { useUser } from './user'

// 用户管理（只有管理员；从头像菜单 Manage users 进入）：添加、改名字、改角色、停用 / 启用、重置密码。
// 没有删除：停用后不能登录，审计记录里的名字还在。

const ROLE_OPTIONS = (Object.keys(ROLE_LABELS) as Role[]).map((r) => ({
  value: r,
  label: ROLE_LABELS[r],
}))

function status(u: User): { text: string; color: string } {
  if (!u.is_active) return { text: 'Disabled', color: 'default' }
  if (u.must_change_password) return { text: 'Must change password', color: 'warning' }
  return { text: 'Active', color: 'success' }
}

export default function UsersPage() {
  const { user: me, updated } = useUser()
  const [users, setUsers] = useState<User[]>()
  const [error, setError] = useState<string>()
  const [adding, setAdding] = useState(false)
  const [shown, setShown] = useState<NewPassword & { reset: boolean }>()

  const load = useCallback(() => {
    listUsers()
      .then(setUsers)
      .catch((e) => setError(e instanceof ApiError ? e.message : 'Could not load the users.'))
  }, [])
  useEffect(load, [load])

  async function act(run: () => Promise<unknown>) {
    setError(undefined)
    try {
      await run()
      load()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Something went wrong.')
    }
  }

  return (
    <>
      <PageHeader
        title="Users"
        subtitle="Who can sign in, and what each role can do. Only admins see this page."
        actions={
          <Button type="primary" onClick={() => setAdding(true)}>
            Add user
          </Button>
        }
      />
      {error && (
        <Alert
          type="error"
          showIcon
          title={error}
          closable
          onClose={() => setError(undefined)}
          style={{ marginBottom: 16 }}
        />
      )}
      <Card padding="16px 24px 12px">
        <Table<User>
          rowKey="id"
          loading={!users}
          dataSource={users}
          pagination={false}
          tableLayout="fixed"
          scroll={{ x: 760 }}
          columns={[
            {
              title: 'Name',
              key: 'name',
              render: (_, u) => (
                <div style={{ minWidth: 0 }}>
                  {/* 名字后面的铅笔可以改名字（改自己的名字时头像和菜单也跟着变） */}
                  <div style={{ display: 'flex', alignItems: 'baseline', gap: 4, minWidth: 0 }}>
                    {/* 不用 ellipsis：改名后它不会重新量宽度，名字会被截短 */}
                    <Typography.Text
                      strong
                      style={{ minWidth: 0, overflowWrap: 'anywhere' }}
                      editable={{
                        text: u.name,
                        tooltip: 'Rename',
                        maxLength: 100,
                        onChange: (name) => {
                          const next = name.trim()
                          if (!next || next === u.name) return
                          act(async () => {
                            const saved = await updateUser(u.id, { name: next })
                            if (u.id === me.id) updated(saved)
                          })
                        },
                      }}
                    >
                      {u.name}
                    </Typography.Text>
                    {u.id === me.id && <span style={{ color: C.muted, flex: 'none' }}>(you)</span>}
                  </div>
                  <div>
                    <Typography.Text type="secondary" ellipsis={{ tooltip: u.email }} style={{ fontSize: 13 }}>
                      {u.email}
                    </Typography.Text>
                  </div>
                </div>
              ),
            },
            {
              title: 'Role',
              key: 'role',
              width: 160,
              render: (_, u) => (
                <Select<Role>
                  size="small"
                  variant="filled"
                  value={u.role}
                  options={ROLE_OPTIONS}
                  style={{ width: 130 }}
                  aria-label={`Role of ${u.name}`}
                  disabled={u.id === me.id} // 不能取消自己的管理员（后端也会拒绝）
                  onChange={(role) => act(() => updateUser(u.id, { role }))}
                />
              ),
            },
            {
              title: 'Status',
              key: 'status',
              width: 190,
              render: (_, u) => (
                <Tag variant="filled" color={status(u).color}>
                  {status(u).text}
                </Tag>
              ),
            },
            {
              title: 'Last sign-in',
              key: 'last',
              width: 140,
              render: (_, u) =>
                u.last_login_at ? whenText(u.last_login_at) : <span style={{ color: C.faint }}>—</span>,
            },
            {
              title: '',
              key: 'actions',
              // 两个描边按钮（Reset password + Disable）加间距和单元格留白约 250px；原来 210 放不下，Disable 超出表格
              width: 260,
              render: (_, u) => (
                // 小号描边按钮（用户 11/23 选的 B）；靠左排，每行的 Reset password 都在同一位置
                <span style={{ display: 'flex', gap: 8, justifyContent: 'flex-start', whiteSpace: 'nowrap' }}>
                  <Popconfirm
                    title={`Reset the password of ${u.name}?`}
                    description="They get a temporary password and must change it when they sign in."
                    okText="Reset"
                    onConfirm={() =>
                      act(async () =>
                        setShown({
                          ...(await resetUserPassword(u.id)),
                          reset: true,
                        }),
                      )
                    }
                  >
                    <Button size="small">Reset password</Button>
                  </Popconfirm>
                  {u.id !== me.id &&
                    (u.is_active ? (
                      <Popconfirm
                        title={`Disable ${u.name}?`}
                        description="They are signed out and cannot sign in until enabled again."
                        okText="Disable"
                        okButtonProps={{ danger: true }}
                        onConfirm={() => act(() => updateUser(u.id, { is_active: false }))}
                      >
                        {/* 停用是有风险的操作：红色，和其他页面的 Delete 按钮一样 */}
                        <Button size="small" danger>
                          Disable
                        </Button>
                      </Popconfirm>
                    ) : (
                      <Button size="small" onClick={() => act(() => updateUser(u.id, { is_active: true }))}>
                        Enable
                      </Button>
                    ))}
                </span>
              ),
            },
          ]}
        />
      </Card>
      <Card title="What each role can do" padding="14px 24px 18px" style={{ marginTop: 16 }}>
        <div style={{ color: C.soft, fontSize: 14, lineHeight: 1.9 }}>
          <div>
            <b>Researcher</b> — every LCA step: goal and scope, import, run the agent, review, results and export
          </div>
          <div>
            <b>Reviewer</b> — reads everything, reviews factors and exports; cannot import, run the agent or change the
            goal and scope
          </div>
          <div>
            <b>Admin</b> — everything a researcher can do, plus this page
          </div>
        </div>
      </Card>

      {adding && (
        <AddUserModal
          onClose={() => setAdding(false)}
          onAdded={(result) => {
            setAdding(false)
            setShown({ ...result, reset: false })
            load()
          }}
        />
      )}
      {shown && <TemporaryPasswordModal shown={shown} onClose={() => setShown(undefined)} />}
    </>
  )
}

function AddUserModal({ onClose, onAdded }: { onClose: () => void; onAdded: (r: NewPassword) => void }) {
  const [form] = Form.useForm<{ name: string; email: string; role: Role }>()
  const [error, setError] = useState<string>()
  const [busy, setBusy] = useState(false)

  async function submit(v: { name: string; email: string; role: Role }) {
    setBusy(true)
    setError(undefined)
    try {
      onAdded(await addUser(v.name, v.email, v.role))
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not add the user.')
      setBusy(false)
    }
  }

  return (
    <Modal
      open
      title="Add user"
      okText="Create user"
      onOk={() => form.submit()}
      onCancel={onClose}
      confirmLoading={busy}
      width={440}
    >
      {error && <Alert type="error" showIcon title={error} style={{ marginTop: 12 }} />}
      <Form
        form={form}
        layout="vertical"
        requiredMark={false}
        onFinish={submit}
        initialValues={{ role: 'researcher' }}
        style={{ marginTop: 12 }}
      >
        <Form.Item label="Name" name="name" rules={[{ required: true, whitespace: true, message: 'Enter a name.' }]}>
          <Input autoComplete="off" />
        </Form.Item>
        <Form.Item
          label="Email"
          name="email"
          rules={[{ required: true, type: 'email', message: 'Enter a valid email.' }]}
        >
          <Input autoComplete="off" />
        </Form.Item>
        <Form.Item label="Role" name="role">
          <Select options={ROLE_OPTIONS} />
        </Form.Item>
      </Form>
      <Alert
        type="info"
        showIcon
        title="A temporary password is shown once after you create the user. They change it the first time they sign in."
      />
    </Modal>
  )
}

function TemporaryPasswordModal({ shown, onClose }: { shown: NewPassword & { reset: boolean }; onClose: () => void }) {
  return (
    <Modal
      open
      title={shown.reset ? 'Password reset' : 'User created'}
      okText="Done"
      onOk={onClose}
      onCancel={onClose}
      cancelButtonProps={{ style: { display: 'none' } }}
      width={440}
    >
      <p style={{ color: C.soft, margin: '12px 0' }}>
        Give this temporary password to <b>{shown.user.name}</b> ({shown.user.email}). It is shown only once; they must
        change it when they sign in.
      </p>
      <Typography.Paragraph
        copyable={{
          text: shown.temporary_password,
          tooltips: ['Copy', 'Copied'],
        }}
        style={{
          fontFamily: FONT_MONO,
          fontSize: 18,
          background: C.canvas,
          padding: '10px 14px',
          borderRadius: 8,
          margin: 0,
        }}
        aria-label="Temporary password"
      >
        {shown.temporary_password}
      </Typography.Paragraph>
    </Modal>
  )
}
