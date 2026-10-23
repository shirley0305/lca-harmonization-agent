import type { Page } from './pages'
import { C, FONT_DISPLAY } from './theme'

// 侧栏底部 Guide：打开当前这一页的说明（这一步是什么、怎么做、要注意什么）。
// 给不熟 LCA 的使用者看；原来散在各页的大段说明文字以后可以挪到这里。

interface Section {
  title: string
  what: string
  how: string[]
  note?: string
}

const GUIDES: Record<Page, Section> = {
  overview: {
    title: 'Overview',
    what: 'Where this study stands in the four ISO 14040/44 steps, what to do next, and the results so far.',
    how: [
      'Follow the “Continue with …” card at the top: it always points to the next thing to do.',
      'Each step card opens that step.',
      'Switch to another study with the card at the top of the side bar.',
    ],
  },
  goal: {
    title: 'Goal & Scope',
    what: 'Step 1 fixes what the study measures and how far it reaches. Every later result is read against it.',
    how: [
      'Functional unit: the amount of service a result refers to, e.g. “1 m2 secured for one man-day”.',
      'Reference flow amount: how many functional units the imported data covers. Results per functional unit are the total divided by it.',
      'System boundary: the life cycle stages, in order. If you import a Matrix next, its stages are used.',
      'Impact categories: GWP100 is the usual one; SEFR and literature factors only give GWP100.',
    ],
    note: 'You can come back and change any of it later.',
  },
  inventory: {
    title: 'Inventory',
    what: 'Step 2 turns the activity files into one inventory: every flow with its quantity, stage and category.',
    how: [
      'Import a file (Matrix, activity list or calculation sheet). Unknown layouts ask you to confirm the columns.',
      'Classify: the agent gives each activity a hotspot category; you can change any of them in the table.',
      'Match factors: the agent suggests up to three emission factors per activity, with its reasons.',
    ],
    note: 'Only the activity names, units and candidate factor names are sent to the language model.',
  },
  review: {
    title: 'Review',
    what: 'Step 3: nothing counts in the results until you accept a factor for it.',
    how: [
      'Items that need a look come first: low confidence, a different unit, or no suitable factor.',
      'Accept the suggestion, use one of the other suggestions, search the library, or mark that none fits.',
      '“Accept … high-confidence” accepts every open suggestion at 90% or more with no other issue.',
    ],
    note: 'Every decision is logged and can be undone.',
  },
  results: {
    title: 'Results',
    what: 'Step 4: impacts per functional unit and where they come from.',
    how: [
      'Hotspots: stage × category, the same view as the expert’s Hotspot sheet.',
      'Completeness: flows not counted yet and why; click one to fix it.',
      'Sensitivity: how much the total would change with the agent’s other suggestions.',
      'Export the dataset (Excel or JSON) with the audit log.',
    ],
  },
  factors: {
    title: 'Emission factors',
    what: 'The factor library: ecoinvent, the Singapore Emission Factors Registry (SEFR) and literature factors.',
    how: ['Search by words in the name, or type a code such as S0299.', 'Each row shows the unit, region and source.'],
  },
  studies: {
    title: 'All studies',
    what: 'Every datapoint of every project and how far it is through the four steps.',
    how: ['Open one to continue where it stopped.'],
  },
}

export default function Guide({ page }: { page: Page }) {
  const g = GUIDES[page]
  return (
    <div style={{ color: C.soft, lineHeight: 1.6 }}>
      <h3 style={{ fontFamily: FONT_DISPLAY, fontSize: 20, fontWeight: 600, color: C.ink, margin: '0 0 8px' }}>{g.title}</h3>
      <p style={{ margin: '0 0 16px' }}>{g.what}</p>
      <div style={{ fontWeight: 600, color: C.ink, marginBottom: 6 }}>How to use it</div>
      <ul style={{ margin: '0 0 16px', paddingLeft: 20 }}>
        {g.how.map((h) => (
          <li key={h} style={{ marginBottom: 6 }}>
            {h}
          </li>
        ))}
      </ul>
      {g.note && <p style={{ margin: 0, padding: '10px 14px', background: C.canvas, borderRadius: 10 }}>{g.note}</p>}
    </div>
  )
}
