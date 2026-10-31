// 页面的名字（侧栏导航、各页的“Continue to …”按钮用同一套）
export type Page = 'overview' | 'goal' | 'inventory' | 'review' | 'results' | 'factors' | 'studies' | 'users'

export type Go = (page: Page) => void
