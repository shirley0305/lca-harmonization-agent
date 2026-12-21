import { afterEach, describe, expect, it } from 'vitest'
import { watchInputs } from './notALogin'

afterEach(() => {
  document.body.innerHTML = ''
})

describe('notALogin', () => {
  it('marks ordinary inputs, now and later, but leaves sign-in fields alone', async () => {
    document.body.innerHTML = `
      <input aria-label="search" />
      <input aria-label="pw" type="password" />
      <input aria-label="mail" autocomplete="email" />
      <textarea aria-label="goal"></textarea>
      <input aria-label="select search" role="combobox" autocomplete="new-password" />`
    const stop = watchInputs(document.body)
    const get = (l: string) => document.querySelector(`[aria-label="${l}"]`)!
    expect(get('search').getAttribute('data-bwignore')).toBe('true')
    expect(get('goal').getAttribute('data-bwignore')).toBe('true')
    // Ant Design 下拉框的搜索框写着 new-password，但不是密码框 → 也要加
    expect(get('select search').getAttribute('data-bwignore')).toBe('true')
    expect(get('pw').hasAttribute('data-bwignore')).toBe(false)
    expect(get('mail').hasAttribute('data-bwignore')).toBe(false)

    // 后来才出现的（弹窗、展开的行）也加上
    const later = document.createElement('div')
    later.innerHTML = '<input aria-label="basis" />'
    document.body.appendChild(later)
    await new Promise((r) => setTimeout(r, 0))
    expect(get('basis').getAttribute('data-1p-ignore')).toBe('true')
    stop()
  })
})
