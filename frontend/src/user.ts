import { createContext, useContext } from 'react'
import type { User } from './api'

// 当前登录的用户（AuthGate.tsx 登录后提供）。页面用 useUser() / useCanEdit() 读。
// 默认值是一个研究员：单独测试某个页面时不用先登录（真正运行时一定有 AuthGate 包着）
export const DEFAULT_USER: User = {
  id: 0,
  name: 'Researcher',
  email: '',
  role: 'researcher',
  must_change_password: false,
  is_active: true,
  last_login_at: null,
}

export interface UserState {
  user: User
  signOut: () => void
  updated: (user: User) => void // 改完密码等，后端返回新的用户信息
}

export const UserContext = createContext<UserState>({
  user: DEFAULT_USER,
  signOut: () => {},
  updated: () => {},
})

export const useUser = () => useContext(UserContext)

// 审核人不能改研究数据（导入、运行 Agent、改 Goal & Scope、新建项目）；后端也会拒绝（app/auth.py）
export const useCanEdit = () => useContext(UserContext).user.role !== 'reviewer'

export const REVIEWER_CANNOT = 'Reviewers can review factors and export, but cannot change the study data.'

export function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean)
  const letters = parts.length > 1 ? parts[0][0] + parts[parts.length - 1][0] : (parts[0] ?? '?').slice(0, 2)
  return letters.toUpperCase()
}

export function passwordProblem(password: string): string | null {
  // 和后端 app/auth.py 的规则一样（后端还会再检查一次）
  if (password.length < 8) return 'Use at least 8 characters.'
  if (!/[A-Za-z]/.test(password) || !/\d/.test(password)) return 'Use both letters and numbers.'
  return null
}
