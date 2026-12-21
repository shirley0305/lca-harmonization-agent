// 12/21 用户：刷新后跳回第一份研究和 Overview → 在浏览器里记住上次的研究和页面（每个浏览器自己记，不存服务器）。
// 浏览器不让存（隐私模式等）时什么都不做，照旧用默认值
import type { Page } from './pages'

const STUDY_KEY = 'cradle.last-study'
const PAGE_KEY = 'cradle.last-page'
const PAGES: Page[] = ['overview', 'goal', 'inventory', 'review', 'results', 'factors', 'ai', 'studies', 'users']

export function lastStudy(): { projectId: number; datapointId: number | null } | null {
  try {
    const v = JSON.parse(localStorage.getItem(STUDY_KEY) ?? 'null') as { projectId?: unknown; datapointId?: unknown } | null
    if (!v || typeof v.projectId !== 'number') return null
    return { projectId: v.projectId, datapointId: typeof v.datapointId === 'number' ? v.datapointId : null }
  } catch {
    return null
  }
}

export function rememberStudy(projectId: number, datapointId: number | null) {
  try {
    localStorage.setItem(STUDY_KEY, JSON.stringify({ projectId, datapointId }))
  } catch {
    // 存不了就算了
  }
}

export function lastPage(): Page {
  try {
    const v = localStorage.getItem(PAGE_KEY)
    return PAGES.includes(v as Page) ? (v as Page) : 'overview'
  } catch {
    return 'overview'
  }
}

export function rememberPage(page: Page) {
  try {
    localStorage.setItem(PAGE_KEY, page)
  } catch {
    // 存不了就算了
  }
}
