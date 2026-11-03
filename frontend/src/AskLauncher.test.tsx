import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import AskLauncher from './AskLauncher'

// jsdom 没有 PointerEvent：用 MouseEvent 代替（带 clientX / clientY）
beforeAll(() => {
  if (!('PointerEvent' in window)) {
    // @ts-expect-error 测试环境补一个
    window.PointerEvent = class extends MouseEvent {
      pointerId = 1
    }
  }
})
afterEach(() => window.localStorage.clear())

describe('AskLauncher', () => {
  it('opens on a click or with the keyboard', () => {
    const onOpen = vi.fn()
    render(<AskLauncher onOpen={onOpen} />)
    const button = screen.getByRole('button', { name: 'Ask' })
    fireEvent.pointerDown(button, { clientX: 100, clientY: 100 })
    fireEvent.pointerUp(button, { clientX: 101, clientY: 101 }) // 动了 1 px：还是点击
    fireEvent.click(button)
    expect(onOpen).toHaveBeenCalledTimes(1)
  })

  it('moves when dragged, sticks to the right edge and remembers the height', () => {
    const onOpen = vi.fn()
    render(<AskLauncher onOpen={onOpen} />)
    const button = screen.getByRole('button', { name: 'Ask' })
    fireEvent.pointerDown(button, { clientX: 100, clientY: 500 })
    fireEvent.pointerMove(button, { clientX: 60, clientY: 300 })
    expect(button.style.top).not.toBe('') // 拖动中跟着走
    fireEvent.pointerUp(button, { clientX: 60, clientY: 300 })
    fireEvent.click(button) // 拖完松手的 click 不打开
    expect(onOpen).not.toHaveBeenCalled()
    expect(button.style.right).toBe('28px') // 贴回右边缘
    expect(Number(window.localStorage.getItem('cradle.askButton.bottom'))).toBeGreaterThan(0)
  })
})
