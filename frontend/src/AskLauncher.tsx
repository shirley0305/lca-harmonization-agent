import { useEffect, useRef, useState } from 'react'
import Icon from './Icon'
import { C } from './theme'

// 研究问答（C1）的入口：页面右下角的浮动按钮（11/3 用户选方案 B，又要求“好看一点、可以拖动”）。
// - 样式（11/3 选 1，参考 Intercom 等助手）：56px 品牌绿实心圆，只放一个对话图标，不写字；
//   悬停时颜色变深、左边出一个黑色小提示 “Ask about this study”
// - 拖动：按住上下拖到任意高度，松手后贴回右边缘（不挡左边侧栏）；位置记在浏览器里，刷新后还在
// - 轻点（或键盘回车）= 打开面板；移动超过 DRAG_PX 才算拖动，拖完不会误开面板

const DRAG_PX = 5
const SIZE = 56
const MARGIN = 16 // 离窗口上下边至少留这么多
const RIGHT = 28
const DEFAULT_BOTTOM = 28
const STORE = 'cradle.askButton.bottom'

function savedBottom(): number {
  try {
    const v = Number(window.localStorage.getItem(STORE))
    return Number.isFinite(v) && v > 0 ? v : DEFAULT_BOTTOM
  } catch {
    return DEFAULT_BOTTOM // 隐私模式等读不了：用默认位置
  }
}

export default function AskLauncher({ onOpen }: { onOpen: () => void }) {
  const ref = useRef<HTMLButtonElement>(null)
  const [bottom, setBottom] = useState(savedBottom)
  const [drag, setDrag] = useState<{ x: number; y: number } | null>(null) // 拖动中：按钮左上角的位置
  const [hover, setHover] = useState(false)
  const start = useRef<{ px: number; py: number; left: number; top: number; moved: boolean } | null>(null)
  const dragged = useRef(false) // 刚拖完：接下来的 click 不算打开

  // 窗口变小时别跑到外面去
  useEffect(() => {
    const clamp = () => {
      const h = ref.current?.offsetHeight ?? SIZE
      setBottom((b) => Math.min(Math.max(b, MARGIN), window.innerHeight - h - MARGIN))
    }
    window.addEventListener('resize', clamp)
    return () => window.removeEventListener('resize', clamp)
  }, [])

  function down(e: React.PointerEvent) {
    const r = ref.current?.getBoundingClientRect()
    if (!r) return
    start.current = { px: e.clientX, py: e.clientY, left: r.left, top: r.top, moved: false }
    ref.current?.setPointerCapture?.(e.pointerId)
  }

  function move(e: React.PointerEvent) {
    const s = start.current
    if (!s) return
    const dx = e.clientX - s.px
    const dy = e.clientY - s.py
    if (!s.moved && Math.hypot(dx, dy) < DRAG_PX) return
    s.moved = true
    setDrag({ x: s.left + dx, y: s.top + dy })
  }

  function up(e: React.PointerEvent) {
    const s = start.current
    start.current = null
    ref.current?.releasePointerCapture?.(e.pointerId)
    if (!s || !s.moved) return // 没拖动：交给 click 打开（键盘、读屏也走 click）
    dragged.current = true
    // 松手：贴回右边缘，高度留在松手的地方
    const h = ref.current?.offsetHeight ?? SIZE
    const top = s.top + (e.clientY - s.py)
    const b = Math.round(Math.min(Math.max(window.innerHeight - top - h, MARGIN), window.innerHeight - h - MARGIN))
    setBottom(b)
    setDrag(null)
    try {
      window.localStorage.setItem(STORE, String(b))
    } catch {
      // 存不了也没关系：只是下次回到默认位置
    }
  }

  const lifted = hover || drag !== null
  return (
    <button
      ref={ref}
      type="button"
      aria-label="Ask"
      onPointerDown={down}
      onPointerMove={move}
      onPointerUp={up}
      onPointerCancel={() => {
        start.current = null
        setDrag(null)
      }}
      onClick={() => {
        if (dragged.current) {
          dragged.current = false
          return
        }
        onOpen()
      }}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      style={{
        position: 'fixed',
        zIndex: 900,
        ...(drag ? { left: drag.x, top: drag.y } : { right: RIGHT, bottom }),
        width: SIZE,
        height: SIZE,
        padding: 0,
        border: 0,
        borderRadius: SIZE / 2,
        background: lifted ? C.pine : C.leaf,
        color: '#fff',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        cursor: drag ? 'grabbing' : 'pointer',
        touchAction: 'none', // 触屏上拖动时不滚动页面
        userSelect: 'none',
        boxShadow: lifted
          ? '0 2px 8px rgba(20, 61, 51, 0.14), 0 12px 28px rgba(20, 61, 51, 0.28)'
          : '0 1px 6px rgba(20, 61, 51, 0.10), 0 8px 24px rgba(20, 61, 51, 0.22)',
        transform: hover && !drag ? 'scale(1.05)' : undefined,
        // 拖动时跟手，不要动画；松手贴边、悬停变色时有一点过渡
        transition: drag ? 'none' : 'bottom 160ms ease, background 160ms ease, box-shadow 160ms ease, transform 160ms ease',
      }}
    >
      <Icon name="chat" size={24} stroke={1.9} />
      {/* 悬停提示：放在按钮左边；拖动时不显示 */}
      <span
        aria-hidden
        style={{
          position: 'absolute',
          right: SIZE + 12,
          top: '50%',
          transform: 'translateY(-50%)',
          background: C.ink,
          color: '#fff',
          fontSize: 12.5,
          fontWeight: 500,
          lineHeight: 1,
          padding: '7px 10px',
          borderRadius: 6,
          whiteSpace: 'nowrap',
          pointerEvents: 'none',
          opacity: hover && !drag ? 1 : 0,
          transition: 'opacity 120ms ease',
        }}
      >
        Ask about this study
      </span>
    </button>
  )
}
