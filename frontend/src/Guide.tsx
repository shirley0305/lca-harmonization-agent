import type { Page } from './pages'
import { C, FONT_DISPLAY } from './theme'
import { Amp } from './ui'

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
      'Ask (the round button at the bottom right, on every page) answers questions about this study from its own data, shows what it is looking up, and lists the activities each answer is based on. You can ask follow-up questions; Start over begins a new conversation.',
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
      'Import a file (Matrix, activity list, calculation sheet or a Word LCA report). Unknown layouts ask you to confirm the columns.',
      'Classify: the agent gives each activity a hotspot category; you can change any of them in the table.',
      'Under each category is its GHG scope (Scope 1 direct, Scope 2 purchased electricity, Scope 3 value chain), set by rules from the category and name. “check” marks transport where the data does not say whose vehicle it is; click the scope to change it.',
      'Match factors: the agent suggests up to three emission factors per activity, with its reasons.',
      'Table or Process map: the same activities as a list, or as a diagram of processes and the flows between them.',
      'Problems found in the file (a sign the wrong way round, a missing unit, a duplicate) show under the activity and in Data checks; fix them, or mark one as OK with a note.',
      'ƒx next to a quantity shows how a calculation sheet worked it out; change a parameter with a reason and the quantities that use it are recalculated.',
    ],
    note: 'Only the activity names, units and candidate factor names are sent to the language model. Company-wide yearly totals in a professional-services file are shared out to the contract by man-days automatically.',
  },
  review: {
    title: 'Review',
    what: 'Step 3: nothing counts in the results until you accept a factor for it.',
    how: [
      'Each row shows the agent’s first choice. Rows that need a look come first: low confidence, a different unit, or no suitable factor.',
      'Tick rows and press “Accept suggested factor” to accept them together; “Select all ≥ 90%” ticks every open suggestion at 90% or more with no other issue.',
      'Open a row with “Other options” to compare the agent’s top three: “Use this” switches to another one, or search the library and pick a factor.',
      'Rows whose unit needs a conversion are skipped in bulk; open them to add the conversion.',
      'No factor fits? In an open row, “Enter a factor” adds your own to the library (name, unit, region, GWP100 and source) and uses it.',
    ],
    note: 'Every decision is logged and can be undone.',
  },
  results: {
    title: 'Results',
    what: 'Step 4: impacts per functional unit and where they come from.',
    how: [
      'The total per functional unit comes with a 95% range: how far it could move given the data quality of each flow.',
      'Breakdown: where the impact comes from. Hotspots by stage, grouped by category (the same view as the expert’s Hotspot sheet), category and use, or GHG scope; then the flows that add the most.',
      'Reliability: how far to trust the total. The 95% range (10,000 simulated runs, wider for flows with poor data quality scores), the data quality of each flow (1 best to 5 worst; click a flow to change a score with a reason), and how much the total would change with the agent’s other suggested factor.',
      'Raw data: every flow by stage and process, with its quantity, factor and result. “Not counted” lists the flows left out and why; click one to fix it.',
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
  users: {
    title: 'Users',
    what: 'Who can sign in and with which role. Only admins see this page (your name at the bottom of the side bar › Manage users).',
    how: [
      'Add user creates the account and shows a temporary password once; give it to the person, who changes it at the first sign-in.',
      'Researchers do every LCA step; reviewers read everything, review factors and export, but cannot import, run the agent or change the goal and scope; admins also manage users.',
      'Forgot password: Reset password gives a new temporary password and unlocks the account (after 5 wrong passwords it is locked for 15 minutes).',
      'Disable instead of deleting: the person is signed out and cannot sign in, and their name stays in the audit log.',
    ],
  },
}

export default function Guide({ page }: { page: Page }) {
  const g = GUIDES[page]
  return (
    <div style={{ color: C.soft, lineHeight: 1.6 }}>
      <h3 style={{ fontFamily: FONT_DISPLAY, fontSize: 20, fontWeight: 600, color: C.ink, margin: '0 0 8px' }}><Amp>{g.title}</Amp></h3>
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
