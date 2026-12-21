// 让测试里可以写 expect(...).toBeInTheDocument() 这类针对网页元素的断言
import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterAll, afterEach } from 'vitest'

// jsdom（测试用的模拟浏览器）没有 window.matchMedia，而 Ant Design 用它判断屏幕宽度
// → 补一个最简单的假实现，否则 antd 组件在测试里会报错
Object.defineProperty(window, 'matchMedia', {
  writable: true,
  value: (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  }),
})

// jsdom 也没有 ResizeObserver（浏览器用它监听元素大小变化），antd 的表格和下拉框要用 → 补一个什么都不做的版本
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver ??= ResizeObserverStub as unknown as typeof ResizeObserver

// jsdom 不支持 getComputedStyle(元素, 伪元素)，antd 表格量滚动条宽度时会调用，测试里会打印
// “Not implemented … pseudo-elements”。测试不需要伪元素的样式 → 忽略第二个参数
const originalGetComputedStyle = window.getComputedStyle.bind(window)
window.getComputedStyle = (element: Element) => originalGetComputedStyle(element)

// jsdom 没有实现 window.scrollTo（切换页面时回到顶部用），每调用一次就打印一行 “Not implemented” → 补一个空的
window.scrollTo = () => {}

// 每个测试结束后清掉渲染出来的页面（vitest 没开 globals 时 Testing Library 不会自动清理，
// 否则上一个测试的页面还留着，同一个按钮会找到两个）
afterEach(() => {
  cleanup()
  // 12/21：页面和研究记在浏览器里（remember.ts）→ 每个测试从干净的状态开始
  try {
    localStorage.clear()
  } catch {
    // 没有 localStorage 的环境
  }
})

// 每个测试文件结束前多等 50 毫秒：antd 有些组件（表单的错误提示等）在卸载时还留着几毫秒后才执行的定时器。
// 如果测试文件刚好在这时结束，模拟浏览器已经拆掉，定时器里的 React 更新找不到 window，
// 报 “ReferenceError: window is not defined”——所有测试都通过了，CI 仍判失败（10/19 PR #48、main 上 CI #63，偶发）
afterAll(() => new Promise((resolve) => setTimeout(resolve, 50)))
