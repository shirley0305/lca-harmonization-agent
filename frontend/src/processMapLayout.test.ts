import { describe, expect, it } from 'vitest'
import type { ProcessMap } from './api'
import { FLOW_H, FLOW_MIN_W, FLOW_W, NO_STAGE_COLOUR, chainOrder, layoutProcessMap, pillWidth, stageColour } from './processMapLayout'

// 两个过程：A（阶段 1）有一个输入、一个输出；B 不在 Goal & Scope 里；A → B 一条中间流
const MAP: ProcessMap = {
  datapoint_id: 1,
  stages: [{ id: 10, name: 'Operations', seq: 1 }],
  processes: [
    { id: 1, name: 'A', stage_id: 10, seq: 1 },
    { id: 2, name: 'B', stage_id: null, seq: 2 },
  ],
  flows: [
    { id: 100, process_id: 1, name: 'Electricity', flow_type: 'input', quantity: 2, unit: 'kWh', mapping_status: 'not_matched' },
    { id: 101, process_id: 1, name: 'Waste', flow_type: 'output', quantity: 1, unit: 'kg', mapping_status: 'not_matched' },
    { id: 102, process_id: 2, name: 'Laptop', flow_type: null, quantity: 0.1, unit: 'unit', mapping_status: 'not_matched' },
  ],
  links: [{ id: 7, from_process_id: 1, to_process_id: 2, flow_name: 'Service', amount: 1, unit: 'unit' }],
}

const byId = (nodes: ReturnType<typeof layoutProcessMap>['nodes'], id: string) => {
  const node = nodes.find((n) => n.id === id)
  if (!node) throw new Error(`no node ${id}`)
  return node
}

describe('layoutProcessMap', () => {
  it('lays the chain out left to right: process A, the intermediate flow, process B', () => {
    const { nodes } = layoutProcessMap(MAP)
    const a = byId(nodes, 'p1').position.x
    const int = byId(nodes, 'i7').position.x
    const b = byId(nodes, 'p2').position.x
    expect(a).toBeLessThan(int)
    expect(int).toBeLessThan(b)
  })

  it("keeps a process's outputs, the intermediate flow and the next process's inputs in separate columns", () => {
    const { nodes } = layoutProcessMap(MAP)
    const out = byId(nodes, 'f101').position.x // A 的输出
    const int = byId(nodes, 'i7').position.x
    const nextIn = byId(nodes, 'f102').position.x // B 的输入
    expect(out).toBeLessThan(int)
    expect(int).toBeLessThan(nextIn)
  })

  it('keeps the line of the chain free: no card in a column the dashed line crosses sits on y = 0', () => {
    const { nodes } = layoutProcessMap(MAP)
    for (const id of ['f101', 'f102']) {
      // A 的输出、B 的输入：虚线沿 y = 0 穿过这两列
      const { y } = byId(nodes, id).position
      expect(y > 0 || y + FLOW_H < 0).toBe(true)
    }
  })

  it('puts inputs left of their process and outputs right of it', () => {
    const { nodes } = layoutProcessMap(MAP)
    const process = byId(nodes, 'p1').position.x
    expect(byId(nodes, 'f100').position.x).toBeLessThan(process)
    expect(byId(nodes, 'f101').position.x).toBeGreaterThan(process)
  })

  it('labels flows IN, OUT, INT, or FLOW when the file has no input / output column', () => {
    const { nodes } = layoutProcessMap(MAP)
    expect(byId(nodes, 'f100').data.kind).toBe('IN')
    expect(byId(nodes, 'f101').data.kind).toBe('OUT')
    expect(byId(nodes, 'i7').data).toMatchObject({ kind: 'INT', name: 'Service', amount: '1 unit' })
    expect(byId(nodes, 'f102').data.kind).toBe('FLOW')
    expect(byId(nodes, 'f102').position.x).toBeLessThan(byId(nodes, 'p2').position.x) // 放在输入一侧
  })

  it('colours processes by stage and greys out those not in the goal and scope', () => {
    const { nodes } = layoutProcessMap(MAP)
    expect(byId(nodes, 'p1').data.colour).toBe(stageColour(1))
    expect(byId(nodes, 'p2').data.colour).toBe(NO_STAGE_COLOUR)
  })

  it('connects every flow to its process and draws the chain as animated lines', () => {
    const { edges } = layoutProcessMap(MAP)
    expect(edges.find((e) => e.id === 'e100')).toMatchObject({ source: 'f100', target: 'p1' })
    expect(edges.find((e) => e.id === 'e101')).toMatchObject({ source: 'p1', target: 'f101' })
    const chain = edges.filter((e) => e.id.startsWith('i7'))
    expect(chain.map((e) => [e.source, e.target])).toEqual([
      ['p1', 'i7'],
      ['i7', 'p2'],
    ])
    expect(chain.every((e) => e.type === 'flowing' && e.animated)).toBe(true) // 会流动的线
  })

  it('dims what does not match the search', () => {
    const { nodes } = layoutProcessMap(MAP, 'elec')
    expect(byId(nodes, 'f100').data.dimmed).toBe(false)
    expect(byId(nodes, 'f101').data.dimmed).toBe(true)
    expect(byId(nodes, 'p1').data.dimmed).toBe(false) // 它的流里有匹配的
    expect(byId(nodes, 'p2').data.dimmed).toBe(true)
  })

  it('gives every node its size, so React Flow never hides it to measure it', () => {
    const { nodes } = layoutProcessMap(MAP)
    expect(nodes.every((n) => typeof n.width === 'number' && typeof n.height === 'number')).toBe(true)
  })

  it('follows the chain of intermediate flows, even when a process is not in the goal and scope', () => {
    // 后端按阶段排：A（阶段 1）、C（阶段 3）、B（对不上阶段 → 最后）；链是 A → B → C
    const map: ProcessMap = {
      ...MAP,
      processes: [
        { id: 1, name: 'A', stage_id: 10, seq: 1 },
        { id: 3, name: 'C', stage_id: 10, seq: 3 },
        { id: 2, name: 'B', stage_id: null, seq: 2 },
      ],
      flows: [],
      links: [
        { id: 7, from_process_id: 1, to_process_id: 2, flow_name: 'S1', amount: 1, unit: 'unit' },
        { id: 8, from_process_id: 2, to_process_id: 3, flow_name: 'S2', amount: 1, unit: 'unit' },
      ],
    }
    expect(chainOrder(map).map((p) => p.name)).toEqual(['A', 'B', 'C'])
    const { nodes } = layoutProcessMap(map)
    const x = (id: string) => byId(nodes, id).position.x
    expect(x('p1')).toBeLessThan(x('p2'))
    expect(x('p2')).toBeLessThan(x('p3'))
  })

  it('keeps the backend order when there are no links (activity-list layout)', () => {
    const map: ProcessMap = { ...MAP, links: [] }
    expect(chainOrder(map).map((p) => p.name)).toEqual(['A', 'B'])
  })

  it('sizes pills by their name: short names are nearly round, long names wrap on a word', () => {
    expect(pillWidth('Laptop')).toBe(FLOW_MIN_W)
    // “CCTV camera 1.7” 最均匀的断法是 “CCTV / camera 1.7” → 按较长一行（10 个字符）算宽度
    expect(pillWidth('CCTV camera 1.7')).toBe(Math.round(10 * 8.2 + 48))
    expect(pillWidth('Transportation (Employee Commute) - Mix of Public Transport')).toBe(FLOW_W)
  })

  it('opens on the first process and its first flows', () => {
    expect(layoutProcessMap(MAP).focus).toEqual(['p1', 'f100', 'f101'])
  })
})
