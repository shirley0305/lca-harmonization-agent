// 12/21 用户：Bitwarden 把系统里的普通输入框（分摊的 man-days、搜索框、数量……）当成登录框，弹 “Save to Bitwarden”。
// 登录后的界面里，给每个普通输入框加上密码管理器认的“跳过”标记（Bitwarden：data-bwignore；1Password：data-1p-ignore；
// LastPass：data-lpignore）。新出现的输入框（弹窗、抽屉、展开的行）也由 MutationObserver 自动加上。
// 不加的：密码框（type=password），以及标了 username / email 的框——改密码时密码管理器照常工作；登录页不在 App 里，不受影响。
// 只看 username / email / 验证码；“密码用途”只认真正的 type=password —— Ant Design 的下拉选择框给搜索框写
// autocomplete="new-password"（为了挡住浏览器自动填充），Bitwarden 正是因此把它当成设新密码的框
const KEEP = new Set(['username', 'email', 'one-time-code'])
const MARKS = ['data-bwignore', 'data-1p-ignore', 'data-lpignore']

export function markInput(el: HTMLInputElement | HTMLTextAreaElement) {
  if (el instanceof HTMLInputElement && el.type === 'password') return
  if (KEEP.has((el.getAttribute('autocomplete') ?? '').toLowerCase())) return
  for (const m of MARKS) if (!el.hasAttribute(m)) el.setAttribute(m, 'true')
}

export function markAll(root: ParentNode) {
  root.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>('input, textarea').forEach(markInput)
}

// 返回停止观察的函数（给 useEffect 的清理用）
export function watchInputs(root: HTMLElement = document.body): () => void {
  markAll(root)
  const observer = new MutationObserver((changes) => {
    for (const c of changes) {
      c.addedNodes.forEach((n) => {
        if (n instanceof HTMLInputElement || n instanceof HTMLTextAreaElement) markInput(n)
        else if (n instanceof HTMLElement) markAll(n)
      })
    }
  })
  observer.observe(root, { childList: true, subtree: true })
  return () => observer.disconnect()
}
