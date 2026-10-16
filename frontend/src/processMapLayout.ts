// Process Map 的布局（M8）：把后端的“过程 + 流 + 链”变成 React Flow 的节点、连线和坐标。
// 单独一个纯函数：不碰页面，测试直接调用。
//
// 照 ADVISE 的 process map：从左到右——输入（IN）→ 过程（PROCESS）→ 输出（OUT）；
// 中间流（INT）也是一个节点，夹在上一个过程和下一个过程之间，把各阶段串成一条链。
//
// 按列排，每列以同一条水平中线居中：
//   [过程 1 的 IN] [过程 1] [过程 1 的 OUT] [INT] [过程 2 的 IN] [过程 2] …
// 所以过程和中间流都在一条直线上，输入、输出在上下对称展开；规则固定，每次画得都一样。
import { MarkerType, type Edge, type Node } from '@xyflow/react'
import type { MapFlow, MapProcess, ProcessMap } from './api'

export const FLOW_W = 210 // 流：胶囊形（同 ADVISE），宽度跟着名字长短走，最宽这么宽
export const FLOW_MIN_W = 100 // 名字很短时（如 Laptop）接近圆形
export const FLOW_H = 60
export const PROC_W = 190
export const PROC_H = 76
export const COL_GAP = 120 // 列与列之间（连线上要放数量）
export const ROW_GAP = 14 // 同一列里上下两个节点之间
const LANE = 40 // 中间流虚线经过的通道高度

// 阶段颜色（按 Goal & Scope 里的顺序取）；对不上阶段的过程用灰色
const STAGE_COLOURS = ['#d9485f', '#2f9e66', '#3fc1cf', '#7950f2', '#e8890c', '#4263eb', '#a61e4d']
export const NO_STAGE_COLOUR = '#868e96'

export function stageColour(seq: number | undefined): string {
  if (seq === undefined) return NO_STAGE_COLOUR
  return STAGE_COLOURS[(seq - 1) % STAGE_COLOURS.length]
}

export type FlowKind = 'IN' | 'OUT' | 'INT' | 'FLOW'

export interface ProcessNodeData extends Record<string, unknown> {
  stageId: number | null
  active?: boolean // 高亮的中心（选中的阶段 / 鼠标指向的节点）：发光
  name: string
  stageName: string | null
  colour: string
  dimmed: boolean
}

export interface FlowNodeData extends Record<string, unknown> {
  kind: FlowKind
  active?: boolean // 鼠标指向它：发光
  name: string
  amount: string // 数量 + 单位，已格式化
  mappingStatus: string | null // 中间流没有因子
  dimmed: boolean
}

const EDGE = '#adb5bd'
const INT_EDGE = '#e8890c'
// 连线上的数量（同 ADVISE：数量写在线上，节点里只放名字）
const LABEL = {
  labelStyle: { fontSize: 10, fontWeight: 600, fill: '#6c757d' },
  labelBgStyle: { fill: '#f4f5f7' },
  labelBgPadding: [3, 1] as [number, number],
}

function amountText(quantity: number | null, unit: string | null): string {
  if (quantity === null) return unit ?? ''
  const q = Number.isInteger(quantity) ? String(quantity) : String(Number(quantity.toPrecision(4)))
  return unit ? `${q} ${unit}` : q
}

function kindOf(f: MapFlow): FlowKind {
  if (f.flow_type === 'input') return 'IN'
  if (f.flow_type === 'output') return 'OUT'
  return 'FLOW' // 活动清单版式没有输入 / 输出
}

// 过程的先后顺序：沿着中间流的链条排（上一个过程的中间流指向谁，下一个就是谁），
// 同一层里按后端给的顺序（= 阶段顺序）。这样即使某个过程对不上阶段，链也总是一个挨一个，
// 橙色线不会穿过别的过程框。有环（不应出现）时剩下的按原顺序接在后面。
export function chainOrder(map: ProcessMap): MapProcess[] {
  const index = new Map(map.processes.map((p, i) => [p.id, i]))
  const indegree = new Map(map.processes.map((p) => [p.id, 0]))
  const next = new Map<number, number[]>()
  for (const l of map.links) {
    if (!index.has(l.from_process_id) || !index.has(l.to_process_id)) continue
    indegree.set(l.to_process_id, (indegree.get(l.to_process_id) ?? 0) + 1)
    next.set(l.from_process_id, [...(next.get(l.from_process_id) ?? []), l.to_process_id])
  }
  const ready = map.processes.filter((p) => indegree.get(p.id) === 0).map((p) => p.id)
  const order: number[] = []
  while (ready.length > 0) {
    ready.sort((a, b) => (index.get(a) ?? 0) - (index.get(b) ?? 0))
    const id = ready.shift() as number
    order.push(id)
    for (const to of next.get(id) ?? []) {
      indegree.set(to, (indegree.get(to) ?? 0) - 1)
      if (indegree.get(to) === 0) ready.push(to)
    }
  }
  for (const p of map.processes) if (!order.includes(p.id)) order.push(p.id)
  const byId = new Map(map.processes.map((p) => [p.id, p]))
  return order.map((id) => byId.get(id) as MapProcess)
}

// 胶囊的宽度：按名字估算；长名字折成两行
export function pillWidth(name: string): number {
  let perLine = name.length
  if (perLine > 14) {
    // 按单词找最均匀的两行断法，用较长那一行算宽度（浏览器也是按单词折行）
    const words = name.split(' ')
    for (let i = 1; i < words.length; i++) {
      const longer = Math.max(words.slice(0, i).join(' ').length, words.slice(i).join(' ').length)
      perLine = Math.min(perLine, longer)
    }
  }
  // 13px 粗体平均每个字符约 8.2px；左右内边距 16 + 边框 3，再留一点余量
  return Math.round(Math.min(FLOW_W, Math.max(FLOW_MIN_W, perLine * 8.2 + 48)))
}

export function layoutProcessMap(
  map: ProcessMap,
  search = '',
): { nodes: Node[]; edges: Edge[]; focus: string[] } {
  const stageById = new Map(map.stages.map((s) => [s.id, s]))
  const processes = chainOrder(map)
  const query = search.trim().toLowerCase()
  const matches = (name: string) => query === '' || name.toLowerCase().includes(query)

  const nodes: Node[] = []
  const edges: Edge[] = []
  const arrow = (colour: string) => ({ type: MarkerType.ArrowClosed, color: colour, width: 16, height: 16 })

  const flowsOf = new Map<number, MapFlow[]>()
  for (const f of map.flows) {
    if (f.process_id === null) continue
    flowsOf.set(f.process_id, [...(flowsOf.get(f.process_id) ?? []), f])
  }

  for (const p of processes) {
    const stage = p.stage_id === null ? undefined : stageById.get(p.stage_id)
    const flows = flowsOf.get(p.id) ?? []
    const id = `p${p.id}`
    nodes.push({
      id,
      type: 'process',
      position: { x: 0, y: 0 },
      // 尺寸写进节点：React Flow 看到有尺寸就不会先隐藏再测量（否则悬停换高亮时节点会闪掉）
      width: PROC_W,
      height: PROC_H,
      data: {
        stageId: p.stage_id,
        name: p.name,
        stageName: stage?.name ?? null,
        colour: stageColour(stage?.seq),
        dimmed: !(matches(p.name) || flows.some((f) => matches(f.name))),
      } satisfies ProcessNodeData,
    })

    for (const f of flows) {
      const fid = `f${f.id}`
      const kind = kindOf(f)
      nodes.push({
        id: fid,
        type: 'flow',
        position: { x: 0, y: 0 },
        width: pillWidth(f.name),
        height: FLOW_H,
        data: {
          kind,
          name: f.name,
          amount: amountText(f.quantity, f.unit),
          mappingStatus: f.mapping_status,
          dimmed: !matches(f.name),
        } satisfies FlowNodeData,
      })
      const [source, target] = kind === 'OUT' ? [id, fid] : [fid, id]
      edges.push({
        id: `e${f.id}`,
        source,
        target,
        data: { kind }, // 高亮时按类型上色（输入绿、输出蓝）
        label: amountText(f.quantity, f.unit),
        ...LABEL,
        style: { stroke: EDGE },
        markerEnd: arrow(EDGE),
      })
    }
  }

  // 中间流：过程 → INT → 下一个过程（橙色虚线）
  for (const l of map.links) {
    const iid = `i${l.id}`
    const from = `p${l.from_process_id}`
    const to = `p${l.to_process_id}`
    nodes.push({
      id: iid,
      type: 'flow',
      position: { x: 0, y: 0 },
      width: pillWidth(l.flow_name),
      height: FLOW_H,
      data: {
        kind: 'INT',
        name: l.flow_name,
        amount: amountText(l.amount, l.unit),
        mappingStatus: null,
        dimmed: !matches(l.flow_name),
      } satisfies FlowNodeData,
    })
    // 中间流：虚线往前“走”（animated），再加一个沿线流动的小圆点（自定义的 flowing 连线）
    const dashed = { stroke: INT_EDGE, strokeWidth: 1.5 }
    const flowing = { type: 'flowing', animated: true }
    edges.push(
      {
        id: `${iid}a`,
        source: from,
        target: iid,
        data: { kind: 'INT' },
        ...flowing,
        label: amountText(l.amount, l.unit),
        ...LABEL,
        style: dashed,
        markerEnd: arrow(INT_EDGE),
      },
      { id: `${iid}b`, source: iid, target: to, data: { kind: 'INT' }, ...flowing, style: dashed, markerEnd: arrow(INT_EDGE) },
    )
  }

  // ---- 坐标：一列列从左往右排，每列以 y = 0 为中线居中 ----
  const byId = new Map(nodes.map((n) => [n.id, n]))
  const kindOfNode = (id: string) => (byId.get(id)?.data as FlowNodeData | undefined)?.kind
  let x = 0
  // keepLaneFree：中间流的虚线沿 y = 0 穿过这一列 → 在中线留一条通道，卡片分成上下两半
  // align：输入列靠右（贴着连线那一侧）、输出列靠左、其他居中——胶囊宽度不一样时也整齐
  const column = (ids: string[], height: number, align: 'left' | 'right' | 'center', keepLaneFree = false) => {
    if (ids.length === 0) return
    const widthOf = (id: string) => byId.get(id)?.width ?? FLOW_W
    const colW = Math.max(...ids.map(widthOf))
    const xOf = (id: string) =>
      align === 'left' ? x : align === 'right' ? x + colW - widthOf(id) : x + (colW - widthOf(id)) / 2
    const step = height + ROW_GAP
    if (keepLaneFree) {
      const above = Math.ceil(ids.length / 2)
      ids.forEach((id, j) => {
        const node = byId.get(id)
        const y = j < above ? -LANE / 2 - (above - j) * step + ROW_GAP : LANE / 2 + (j - above) * step
        if (node) node.position = { x: xOf(id), y }
      })
    } else {
      const total = ids.length * step - ROW_GAP
      ids.forEach((id, j) => {
        const node = byId.get(id)
        if (node) node.position = { x: xOf(id), y: -total / 2 + j * step }
      })
    }
    x += colW + COL_GAP
  }
  const hasLinkIn = (id: number) => map.links.some((l) => l.to_process_id === id)
  const hasLinkOut = (id: number) => map.links.some((l) => l.from_process_id === id)
  for (const p of processes) {
    const flowIds = (flowsOf.get(p.id) ?? []).map((f) => `f${f.id}`)
    column(flowIds.filter((id) => kindOfNode(id) !== 'OUT'), FLOW_H, 'right', hasLinkIn(p.id)) // 输入（和没有类型的）
    column([`p${p.id}`], PROC_H, 'center')
    column(flowIds.filter((id) => kindOfNode(id) === 'OUT'), FLOW_H, 'left', hasLinkOut(p.id)) // 输出
    column(
      map.links.filter((l) => l.from_process_id === p.id).map((l) => `i${l.id}`),
      FLOW_H,
      'center',
    ) // 从这个过程出去的中间流
  }

  // 打开时先对准第一个过程和它旁边的几个流（字看得清）；看全貌用“适应窗口”按钮
  const first = processes[0]
  const focus = first
    ? [`p${first.id}`, ...(flowsOf.get(first.id) ?? []).slice(0, 6).map((f) => `f${f.id}`)]
    : []
  return { nodes, edges, focus }
}
