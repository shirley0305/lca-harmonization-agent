import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { shareText } from './format'
import { Alert, Empty, Input, Segmented, Spin, Tooltip } from 'antd'
import {
  BaseEdge,
  Controls,
  Handle,
  MarkerType,
  Panel,
  Position,
  ReactFlow,
  getBezierPath,
  getViewportForBounds,
  useReactFlow,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
} from '@xyflow/react'
import { toPng } from 'html-to-image'
import '@xyflow/react/dist/style.css'
import { ApiError, getProcessMap, type ProcessMap } from './api'
import {
  FLOW_H,
  FLOW_W,
  NO_STAGE_COLOUR,
  PROC_H,
  PROC_W,
  layoutProcessMap,
  stageColour,
  type FlowKind,
  type FlowNodeData,
  type ProcessNodeData,
} from './processMapLayout'

// Process Map（M8）：照 ADVISE 的 process map 画清单——输入（IN）→ 过程（PROCESS）→ 输出（OUT），
// 中间流（INT）把各阶段的过程串成一条链（线会流动）；线上标数量。
// 交互：点图例里的阶段（或点一个过程）→ 这个阶段高亮、画面移过去，其余变暗；鼠标指向节点 → 它和相连的节点高亮。
// 只读：编辑在活动清单里做。

const CANVAS = '#f4f5f7'
// 连线的接头：小圆点（同 ADVISE）
const dot = { width: 6, height: 6, minWidth: 0, minHeight: 0, background: '#343a40', border: 'none' }
// 没连线的一端：接头照样留着（连线定位要用），只是不显示——同 ADVISE，只在连了线的一端有小黑点
const hiddenDot = { ...dot, opacity: 0 }

// 流的颜色（同 ADVISE：输入绿、输出蓝、中间流橙）
const KIND_COLOUR: Record<FlowKind, string> = {
  IN: '#2f9e44',
  OUT: '#1971c2',
  INT: '#e8590c',
  FLOW: '#495057',
}
const KIND_TINT: Record<FlowKind, string> = { IN: '#ebfbee', OUT: '#e7f5ff', INT: '#fff4e6', FLOW: '#f1f3f5' }

// 高亮时的光晕
const glow = (colour: string, strong = false) =>
  strong ? `0 0 0 3px ${colour}33, 0 0 22px ${colour}88` : `0 0 0 3px ${colour}26, 0 4px 14px ${colour}40`

function ProcessNode({ data }: NodeProps<Node<ProcessNodeData>>) {
  return (
    <div
      title={data.stageName ? `${data.name} · ${data.stageName}` : `${data.name} · not in the goal and scope`}
      style={{
        position: 'relative',
        width: PROC_W,
        height: PROC_H,
        background: `linear-gradient(180deg, ${data.colour}14, ${data.colour}33)`, // 阶段颜色的浅底
        border: `${data.active ? 3.5 : 3}px solid ${data.colour}`,
        borderRadius: 16, // 大圆角（同 ADVISE）
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: '0 12px',
        boxSizing: 'border-box',
        boxShadow: data.active ? glow(data.colour, true) : '0 1px 3px rgba(16, 24, 40, 0.08)',
        opacity: data.dimmed ? 0.25 : 1,
        transition: 'opacity 200ms, box-shadow 200ms, border-width 200ms',
      }}
    >
      <Handle type="target" position={Position.Left} style={dot} />
      <Handle type="source" position={Position.Right} style={dot} />
      {/* 顶边上的标签，用阶段颜色（同 ADVISE） */}
      <span
        style={{
          position: 'absolute',
          top: -13,
          left: '50%',
          transform: 'translateX(-50%)',
          background: data.colour,
          color: '#fff',
          fontSize: 11,
          fontWeight: 800,
          letterSpacing: 0.5,
          borderRadius: 12,
          padding: '3px 13px',
        }}
      >
        PROCESS
      </span>
      <div
        style={{
          fontSize: 14,
          fontWeight: 700,
          color: '#1d2f5c',
          textAlign: 'center',
          lineHeight: 1.25,
          overflow: 'hidden',
          display: '-webkit-box',
          WebkitLineClamp: 2,
          WebkitBoxOrient: 'vertical',
        }}
      >
        {data.name}
      </div>
    </div>
  )
}

// 流的因子状态（#18，来自审核页 #9）。平时按类型上色（输入绿、输出蓝，同 ADVISE），图干净；
// 图例里 “Colour flows by” 切到 “Status” 时，流改按状态上色——要看的时候才出现，不额外加标记
const STATUS_STYLE: Record<string, { colour: string; tint: string; text: string; dashed?: boolean }> = {
  approved: { colour: '#2f9e44', tint: '#ebfbee', text: 'Approved' },
  suggested: { colour: '#e67700', tint: '#fff4e6', text: 'To review' },
  rejected: { colour: '#868e96', tint: '#f1f3f5', text: 'No suitable factor' },
  not_matched: { colour: '#adb5bd', tint: '#fff', text: 'Not matched yet', dashed: true },
}
const STATUS_ORDER = ['approved', 'suggested', 'rejected', 'not_matched']
const statusStyle = (status: string) => STATUS_STYLE[status] ?? STATUS_STYLE.not_matched

type ColourBy = 'type' | 'status'
// 上色方式由图例切换，流节点从这里读（不用重新计算布局）
const ColourByContext = createContext<ColourBy>('type')

function FlowNode({ data, width }: NodeProps<Node<FlowNodeData>>) {
  const byStatus = useContext(ColourByContext) === 'status'
  const status = data.mappingStatus ? statusStyle(data.mappingStatus) : null
  // 按状态上色时：有因子状态的流用状态色；中间流不需要因子，变淡退到背景
  const colour = byStatus && status ? status.colour : KIND_COLOUR[data.kind]
  const tint = byStatus && status ? status.tint : KIND_TINT[data.kind]
  const faded = byStatus && !status
  const title = [data.name, data.amount, status && `factor: ${status.text.toLowerCase()}`].filter(Boolean).join(' · ')
  return (
    <div
      title={title}
      style={{
        position: 'relative',
        width: width ?? FLOW_W, // 宽度跟着名字长短走（布局里算好的）
        height: FLOW_H,
        background: data.active || (byStatus && status) ? tint : '#fff',
        border: `${data.active ? 3.5 : 3}px ${byStatus && status?.dashed ? 'dashed' : 'solid'} ${colour}`,
        borderRadius: FLOW_H / 2, // 胶囊形
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: '0 16px',
        boxSizing: 'border-box',
        boxShadow: data.active ? glow(colour) : '0 1px 3px rgba(16, 24, 40, 0.06)',
        opacity: data.dimmed ? 0.22 : faded ? 0.4 : 1,
        transition: 'opacity 200ms, box-shadow 200ms, background 200ms',
      }}
    >
      {/* 输入（和没有类型的）只从右端连出去；输出只从左端连进来；中间流两端都连 */}
      <Handle type="target" position={Position.Left} style={data.kind === 'OUT' || data.kind === 'INT' ? dot : hiddenDot} />
      <Handle type="source" position={Position.Right} style={data.kind === 'OUT' ? hiddenDot : dot} />
      {/* 右上角的类型标签：白底小胶囊（同 ADVISE） */}
      <span
        style={{
          position: 'absolute',
          top: -11,
          right: 4,
          fontSize: 10.5,
          fontWeight: 700,
          color: '#495057',
          background: '#fff',
          border: '1.5px solid #ced4da',
          borderRadius: 11,
          padding: '0 7px',
          lineHeight: '18px',
        }}
      >
        {data.kind}
      </span>
      <div
        style={{
          fontSize: 13,
          fontWeight: 700,
          color: colour, // 文字用类型颜色
          textAlign: 'center',
          lineHeight: 1.2,
          overflow: 'hidden',
          display: '-webkit-box',
          WebkitLineClamp: 2,
          WebkitBoxOrient: 'vertical',
        }}
      >
        {data.name}
      </div>
    </div>
  )
}

const nodeTypes = { process: ProcessNode, flow: FlowNode }

// 系统设置了“减少动态效果”的用户不放流动的圆点（无障碍的常规做法）
const reducedMotion = () =>
  typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

// 中间流的连线：虚线往前走（animated）+ 一个沿线流动的小圆点，像物料从上一个过程流向下一个过程
function FlowingEdge(props: EdgeProps) {
  const [path, labelX, labelY] = getBezierPath(props)
  const faded = Number(props.style?.opacity ?? 1) < 1
  return (
    <>
      <BaseEdge
        id={props.id}
        path={path}
        style={props.style}
        markerEnd={props.markerEnd}
        label={props.label}
        labelX={labelX}
        labelY={labelY}
        labelStyle={props.labelStyle}
        labelBgStyle={props.labelBgStyle}
        labelBgPadding={props.labelBgPadding}
        labelBgBorderRadius={props.labelBgBorderRadius}
      />
      {!faded && !reducedMotion() && (
        <circle r={4} fill={KIND_COLOUR.INT} stroke="#fff" strokeWidth={1.5}>
          <animateMotion dur="2.4s" repeatCount="indefinite" path={path} />
        </circle>
      )}
    </>
  )
}

const edgeTypes = { flowing: FlowingEdge }

type StageKey = number | 'none' // 'none' = 不在 Goal & Scope 里的过程

// ---- 右上角工具栏：全屏、导出 PNG、回到起始视图 ----

const icon = (d: string) => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d={d} />
  </svg>
)
const ICONS = {
  fullscreen: icon('M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5'),
  exitFullscreen: icon('M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5'),
  download: icon('M12 4v11M7 10l5 5 5-5M5 20h14'),
  reset: icon('M4 12a8 8 0 1 0 3-6.2M4 4v5h5'),
}

function ToolButton({ label, onClick, children }: { label: string; onClick: () => void; children: React.ReactNode }) {
  return (
    <Tooltip title={label}>
      <button
        type="button"
        aria-label={label}
        onClick={onClick}
        style={{
          width: 32,
          height: 32,
          display: 'inline-flex',
          alignItems: 'center',
          justifyContent: 'center',
          background: '#fff',
          border: '1.5px solid #2f6f4f',
          borderRadius: 6,
          color: '#2f6f4f',
          cursor: 'pointer',
        }}
      >
        {children}
      </button>
    </Tooltip>
  )
}

interface ToolbarProps {
  focus: string[]
  container: () => HTMLElement | null
  fileName: string
  clearHighlight: () => void
  full: boolean
}

function Toolbar({ focus, container, fileName, clearHighlight, full }: ToolbarProps) {
  // 用实例上的 getNodesBounds：它读 React Flow 量好的节点尺寸（我们传进去的节点对象里没有）
  const { fitView, getNodes, getNodesBounds } = useReactFlow()

  const exportPng = async () => {
    // 先清掉悬停高亮，等淡入动画（120 ms）走完再拍，导出的是完整、不变淡的图
    clearHighlight()
    await new Promise((resolve) => setTimeout(resolve, 200))
    // React Flow 官方做法：按所有节点的范围算一个视图，把画布那一层画成图片
    const width = 2400
    const bounds = getNodesBounds(getNodes())
    const height = Math.min(4000, Math.max(600, Math.round((bounds.height / bounds.width) * width)))
    const viewport = getViewportForBounds(bounds, width, height, 0.05, 2, 0.05)
    const layer = container()?.querySelector<HTMLElement>('.react-flow__viewport')
    if (!layer) return
    toPng(layer, {
      backgroundColor: CANVAS,
      width,
      height,
      style: {
        width: `${width}px`,
        height: `${height}px`,
        transform: `translate(${viewport.x}px, ${viewport.y}px) scale(${viewport.zoom})`,
      },
    }).then((url) => {
      const a = document.createElement('a')
      a.download = fileName
      a.href = url
      a.click()
    })
  }

  return (
    <Panel position="top-right" style={{ display: 'flex', gap: 8 }}>
      {/* 不支持全屏的浏览器（如 iPhone 上的 Safari）不显示这个按钮，免得点了没反应 */}
      {document.fullscreenEnabled && (
        <ToolButton
          label={full ? 'Exit full screen' : 'Full screen'}
          onClick={() => void (full ? document.exitFullscreen?.() : container()?.requestFullscreen?.())}
        >
          {full ? ICONS.exitFullscreen : ICONS.fullscreen}
        </ToolButton>
      )}
      <ToolButton label="Export as PNG" onClick={() => void exportPng()}>
        {ICONS.download}
      </ToolButton>
      <ToolButton label="Reset view" onClick={() => void fitView({ nodes: focus.map((id) => ({ id })), maxZoom: 1, padding: 0.3 })}>
        {ICONS.reset}
      </ToolButton>
    </Panel>
  )
}

interface KeyItem {
  label: string
  colour: string
  tint: string
  count: number
  dashed?: boolean
}

// 按类型上色时的说明（中间流 = 过程之间的连接）
function typeKey(map: ProcessMap): KeyItem[] {
  const count = (t: string | null) => map.flows.filter((f) => f.flow_type === t).length
  const items: KeyItem[] = [
    { label: 'Input', colour: KIND_COLOUR.IN, tint: KIND_TINT.IN, count: count('input') },
    { label: 'Output', colour: KIND_COLOUR.OUT, tint: KIND_TINT.OUT, count: count('output') },
    { label: 'Intermediate', colour: KIND_COLOUR.INT, tint: KIND_TINT.INT, count: map.links.length },
  ]
  const untyped = map.flows.length - count('input') - count('output')
  if (untyped > 0) items.push({ label: 'Flow (no type)', colour: KIND_COLOUR.FLOW, tint: KIND_TINT.FLOW, count: untyped })
  return items
}

// 按因子状态上色时的说明
function statusKey(map: ProcessMap): KeyItem[] {
  return STATUS_ORDER.map((st) => ({
    label: STATUS_STYLE[st].text,
    colour: STATUS_STYLE[st].colour,
    tint: STATUS_STYLE[st].tint,
    dashed: STATUS_STYLE[st].dashed,
    count: map.flows.filter((f) => f.mapping_status === st).length,
  }))
}

function Legend({
  map,
  selected,
  onSelect,
  colourBy,
  onColourBy,
}: {
  map: ProcessMap
  selected: StageKey | null
  onSelect: (stage: StageKey | null) => void
  colourBy: ColourBy
  onColourBy: (c: ColourBy) => void
}) {
  const unmatched = map.processes.some((p) => p.stage_id === null)
  const item = (key: StageKey, colour: string, label: string) => {
    const active = selected === key
    return (
      <button
        key={key}
        type="button"
        aria-pressed={active}
        onClick={() => onSelect(active ? null : key)} // 再点一次取消
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 6,
          fontSize: 12,
          color: '#343a40',
          fontWeight: active ? 600 : 400,
          background: active ? `${colour}1f` : 'transparent',
          border: 'none',
          borderRadius: 6,
          padding: '3px 6px',
          whiteSpace: 'nowrap',
          cursor: 'pointer',
          textAlign: 'left',
          opacity: selected !== null && !active ? 0.5 : 1,
          transition: 'opacity 200ms, background 200ms',
        }}
      >
        <span style={{ width: 14, height: 14, borderRadius: 3, border: `1.5px solid ${colour}`, background: `${colour}33` }} />
        {label}
      </button>
    )
  }
  // 10/28 修：图例以前浮在画布左下角，阶段多了会压住节点；现在是画布上方的一条横栏，永远不挡图
  const label = { fontSize: 12, fontWeight: 600, color: '#343a40', whiteSpace: 'nowrap' as const }
  return (
    <div
      aria-label="Legend"
      // 固定两行：第一行阶段，第二行 “Colour flows by”（10/28 修：以前按宽度自动排，
      // 选 Type 时在右边、选 Status 时说明变长掉到下一行，切换时跳来跳去）
      style={{
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'flex-start',
        gap: 8,
        padding: '10px 14px',
        borderBottom: '1px solid #e9ecef',
        background: '#fff',
      }}
    >
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '2px 4px' }}>
        <span style={{ ...label, marginRight: 4 }}>Stages</span>
        {/* 12/15：分摊的阶段写明结果里只算多少（图上的数量是文件里的原始量，如全公司一年） */}
        {map.stages.map((s) =>
          item(
            s.id,
            stageColour(s.seq),
            s.allocation_share != null ? `${s.name} (${shareText(s.allocation_share, 1)} counted in results)` : s.name,
          ),
        )}
        {unmatched && item('none', NO_STAGE_COLOUR, 'Not in the goal and scope')}
        <span style={{ fontSize: 11, color: '#868e96', marginLeft: 6, whiteSpace: 'nowrap' }}>
          {map.stages.length} Stages • {map.processes.length} Processes • {map.flows.length} Flows
        </span>
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '4px 12px' }}>
        <span style={label}>Colour flows by</span>
        <Segmented<ColourBy>
          size="small"
          value={colourBy}
          onChange={onColourBy}
          options={[
            { value: 'type', label: 'Type' },
            { value: 'status', label: 'Status' },
          ]}
        />
        {/* 两种上色方式都有同样格式的说明：色块 + 含义 + 条数 */}
        {(colourBy === 'type' ? typeKey(map) : statusKey(map)).map((k) => (
          <span
            key={k.label}
            style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, color: '#343a40', whiteSpace: 'nowrap' }}
          >
            <span
              style={{
                width: 14,
                height: 14,
                borderRadius: 7,
                border: `2px ${k.dashed ? 'dashed' : 'solid'} ${k.colour}`,
                background: k.tint,
                boxSizing: 'border-box',
                flex: 'none',
              }}
            />
            {k.label} ({k.count})
          </span>
        ))}
      </div>
    </div>
  )
}

// 选中阶段时，画面平滑地移到这个阶段（要在 <ReactFlow> 里面才能用 useReactFlow）
function FocusOn({ ids }: { ids: string[] | null }) {
  const { fitView } = useReactFlow()
  const key = ids?.join(',') ?? ''
  useEffect(() => {
    if (ids && ids.length > 0) void fitView({ nodes: ids.map((id) => ({ id })), duration: 600, padding: 0.08, maxZoom: 1 })
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 只在选中的阶段变化时移动
  }, [key])
  return null
}

export default function ProcessMapView({ datapointId }: { datapointId: number }) {
  const [map, setMap] = useState<ProcessMap | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [search, setSearch] = useState('')
  const [hovered, setHovered] = useState<string | null>(null)
  const [stage, setStage] = useState<StageKey | null>(null)
  const [colourBy, setColourBy] = useState<ColourBy>('type') // 流按类型还是按因子状态上色
  const box = useRef<HTMLDivElement>(null)
  // 全屏：浏览器把外框放大到整个屏幕，画布要跟着撑满（平时固定 620 高）
  const [full, setFull] = useState(false)
  useEffect(() => {
    const onChange = () => setFull(document.fullscreenElement !== null && document.fullscreenElement === box.current)
    document.addEventListener('fullscreenchange', onChange)
    return () => document.removeEventListener('fullscreenchange', onChange)
  }, [])

  useEffect(() => {
    let active = true
    getProcessMap(datapointId)
      .then((m) => active && setMap(m))
      .catch((e) => active && setError(e instanceof ApiError ? e.message : 'Could not load the process map.'))
    return () => {
      active = false
    }
  }, [datapointId])

  // 搜索只改“淡化”，不改位置；几百个节点重新算一遍很快
  const layout = useMemo(() => (map ? layoutProcessMap(map, search) : null), [map, search])

  // 选中的阶段：它的过程 + 和这些过程直接相连的流（输入、输出、中间流）
  const stageIds = useMemo(() => {
    if (!map || stage === null) return null
    const ids = map.processes
      .filter((p) => (p.stage_id ?? 'none') === stage)
      .map((p) => `p${p.id}`)
    return ids.length > 0 ? ids : null
  }, [map, stage])

  // 高亮：选了阶段 → 这个阶段；否则鼠标指向的节点。高亮的节点和它们之间的连线保留，其余变暗
  const view = useMemo(() => {
    if (!layout) return null
    const centre = stageIds ?? (hovered ? [hovered] : null)
    if (!centre) return { ...layout, group: null }
    // 只往外扩一层：和中心直接相连的节点（不会顺着链一路亮下去）
    const middle = new Set(centre)
    const near = new Set(centre)
    for (const e of layout.edges) {
      if (middle.has(e.source) || middle.has(e.target)) {
        near.add(e.source)
        near.add(e.target)
      }
    }
    const nodes: Node[] = layout.nodes.map((n) => {
      if (middle.has(n.id)) return { ...n, data: { ...n.data, active: true } } // 中心：发光
      return near.has(n.id) ? n : { ...n, data: { ...n.data, dimmed: true } }
    })
    // 高亮的连线：换成类型颜色（输入绿、输出蓝、中间流橙）、加粗、带光晕；数量标签变成白底
    const edges: Edge[] = layout.edges.map((e) => {
      if (!(middle.has(e.source) || middle.has(e.target))) {
        return { ...e, style: { ...e.style, opacity: 0.1 }, label: undefined }
      }
      const colour = KIND_COLOUR[((e.data as { kind?: FlowKind } | undefined)?.kind ?? 'FLOW') as FlowKind]
      return {
        ...e,
        // 高亮的线细一点、光晕淡一点：二十多根线汇到同一个过程时不会挤成一大束
        style: { ...e.style, stroke: colour, strokeWidth: 1.5, filter: `drop-shadow(0 0 2px ${colour}55)` },
        markerEnd: { type: MarkerType.ArrowClosed, color: colour, width: 14, height: 14 },
        labelStyle: { fontSize: 10.5, fontWeight: 700, fill: '#343a40' },
        labelBgStyle: { fill: '#fff', stroke: '#dee2e6' },
        labelBgPadding: [5, 2] as [number, number],
        labelBgBorderRadius: 4,
      }
    })
    // group：选中阶段的整组节点（镜头对准它们）
    return { ...layout, nodes, edges, group: stageIds ? [...near] : null }
  }, [layout, hovered, stageIds])

  const onEnter = useCallback((_: unknown, n: Node) => setHovered(n.id), [])
  const onLeave = useCallback(() => setHovered(null), [])
  const clearHighlight = useCallback(() => {
    setHovered(null)
    setStage(null)
  }, [])
  // 点一个过程 = 选中它的阶段；再点一次取消
  const onNodeClick = useCallback((_: unknown, n: Node) => {
    if (n.type !== 'process') return
    const key: StageKey = (n.data as ProcessNodeData).stageId ?? 'none'
    setStage((current) => (current === key ? null : key))
  }, [])

  if (error) return <Alert type="error" showIcon title={error} />
  if (!map || !view) return <Spin description="Loading the process map…" />
  if (map.processes.length === 0) return <Empty description="Import a matrix to see its process map." />

  return (
    <div
      ref={box}
      style={{
        border: full ? 'none' : '1px solid #dee2e6',
        borderRadius: full ? 0 : 10,
        overflow: 'hidden',
        background: CANVAS,
        ...(full ? { height: '100vh', display: 'flex', flexDirection: 'column' } : {}),
      }}
    >
      <Legend map={map} selected={stage} onSelect={setStage} colourBy={colourBy} onColourBy={setColourBy} />
      <div style={full ? { flex: 1, minHeight: 0 } : { height: 620 }}>
        <ColourByContext.Provider value={colourBy}>
          <ReactFlow
            nodes={view.nodes}
            edges={view.edges}
            nodeTypes={nodeTypes}
            edgeTypes={edgeTypes}
            fitView
            // 打开时对准第一个过程和它旁边的流；看全貌点左下角的“适应窗口”
            fitViewOptions={{ nodes: view.focus.map((id) => ({ id })), maxZoom: 1, padding: 0.3 }}
            minZoom={0.05}
            nodesDraggable={false}
            nodesConnectable={false}
            onNodeMouseEnter={onEnter}
            onNodeMouseLeave={onLeave}
            onNodeClick={onNodeClick}
            onPaneClick={() => setStage(null)} // 点空白处取消选中
            proOptions={{ hideAttribution: true }}
            style={{ background: CANVAS }}
          >
            <Panel position="top-left">
              <Input.Search
                allowClear
                size="small"
                placeholder="Search processes and flows"
                aria-label="Search the process map"
                style={{ width: 240 }}
                onChange={(e) => setSearch(e.target.value)}
              />
            </Panel>
            <Toolbar
              focus={view.focus}
              container={() => box.current}
              fileName={`process-map-${datapointId}.png`}
              clearHighlight={clearHighlight}
              full={full}
            />
            <FocusOn ids={view.group} />
            <Controls showInteractive={false} position="bottom-right" />
          </ReactFlow>
        </ColourByContext.Provider>
      </div>
      <div style={{ padding: '8px 14px', borderTop: '1px solid #dee2e6', fontSize: 12, color: '#868e96', background: '#fff' }}>
        Read-only. IN = input, OUT = output, INT = intermediate flow linking one process to the next; quantities are
        on the lines. Click a stage in the legend (or a process) to highlight it; click again or on the background to
        clear. Point at a node to highlight what it connects to.
      </div>
    </div>
  )
}
