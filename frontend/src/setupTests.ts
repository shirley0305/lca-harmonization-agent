// 让测试里可以写 expect(...).toBeInTheDocument() 这类针对网页元素的断言
import '@testing-library/jest-dom/vitest'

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
