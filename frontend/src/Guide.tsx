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
      'Ask (the round button at the bottom right, on every page) answers questions about this study from its own data, shows what it is looking up, and lists the activities each answer is based on. It also answers method questions (how matching, allocation or the 95% range work) from the method notes, shown as “From the method notes”.',
      'Rate an answer with the thumbs under it. For a poor answer, say what was wrong; your team can then add the question to the assistant’s test set on the AI evaluation page.',
      'Every number in an answer is checked against what Ask looked up. A number it cannot confirm is listed in an amber note under the answer: check it before using it.',
      'Keep asking follow-up questions in the same conversation; it is saved, so it is still there when you come back. Long conversations keep the recent questions and a short summary of the earlier ones. Use New chat when you change topic, and History to reopen or delete an older conversation — only you can see yours.',
    ],
  },
  goal: {
    title: 'Goal & Scope',
    what: 'Step 1 fixes what the study measures and how far it reaches. Every later result is read against it.',
    how: [
      'Functional unit: the amount of service a result refers to, e.g. “1 m2 secured for one man-day”.',
      'Reference flow amount: how many functional units the imported data covers. Results per functional unit are the total divided by it.',
      'System boundary: the life cycle stages, in order. With a Matrix file, import it first: its stages, the functional-unit conversion and any allocation are filled in here for you to check.',
      'Impact categories: GWP100 is the usual one; SEFR and literature factors only give GWP100.',
      'Allocation: when a stage holds company-wide yearly totals (overhead, organisation level), enter this study’s share, e.g. contract man-days of company man-days per year. The page shows the share counted, e.g. “= 0.083% counted”, and only that share goes into the results. Stage names that look company-wide get a reminder.',
    ],
    note: 'You can come back and change any of it later. A professional-services Matrix fills in the allocation from its Further Analysis table when you import it.',
  },
  inventory: {
    title: 'Inventory',
    what: 'Step 2 turns the activity files into one inventory: every flow with its quantity, stage and category.',
    how: [
      'Import file (top right) opens the files: add a Matrix, activity list, calculation sheet or Word LCA report, and see or delete earlier imports. Unknown layouts ask you to confirm the columns.',
      'Classify (next to the Category heading in the table): the agent gives each activity a hotspot category; you confirm before it runs, and can change any category in the table.',
      'Under each category is its GHG scope (Scope 1 direct, Scope 2 purchased electricity, Scope 3 value chain), set by rules from the category and name. “check” marks transport where the data does not say whose vehicle it is; click the scope to change it.',
      'Table or Process map: the same activities as a list, or as a diagram of processes and the flows between them.',
      'Problems found in the file (a sign the wrong way round, a missing unit, a duplicate) show under the activity and in Data checks; fix them, or mark one as OK with a note.',
      'ƒx next to a quantity shows how a calculation sheet worked it out; change a parameter with a reason and the quantities that use it are recalculated.',
    ],
    note: 'Only the activity names, units and candidate factor names are sent to the language model. The quantities here are the file’s own; an allocated stage (set in Goal & Scope) is shown in full here and in the process map, and only its share counts in the results. To remove an import, delete it in the files list (Import file): this is refused only when some of its activities have been reviewed.',
  },
  review: {
    title: 'Match & review',
    what: 'Step 3: the agent suggests emission factors, and nothing counts in the results until you accept a factor for it.',
    how: [
      'Match (next to the Suggested factor heading; before any suggestion, the button in the middle of the page): the agent suggests up to three emission factors per activity, with its reasons and confidence. You confirm before it runs; later you can match only the activities without a suggestion.',
      'Each row shows the agent’s first choice. Rows that need a look come first: low confidence, a different unit, or no suitable factor.',
      'The card above the table sorts the open suggestions into three groups by confidence: Quick confirm (0.9 or above, usually right), Compare the options (0.8–0.9, often one of the other two suggestions is right) and Careful review (below 0.8 or no suggestion: search the library). The filter buttons show one group at a time, lowest confidence first.',
      'Tick rows and press “Accept suggested factor” to accept them together; “Select these” under Quick confirm ticks every suggestion at 0.9 or more with no other issue.',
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
      'The total per functional unit comes with a 95% range, written “0.93 to 1.40”: how far it could move given the data quality of each flow.',
      'A note at the top says when the file’s conversion to functional units differs from the reference amount in Goal & Scope, or which stage is only counted in part (allocation). Close a note once you have checked it.',
      'Breakdown: where the impact comes from. Hotspots by stage, grouped by Category (the same view as the expert’s Hotspot sheet), Use (category split by use) or Scope (GHG scope); then the flows that add the most.',
      'Reliability: how far to trust the total. The 95% range (10,000 simulated runs, wider for flows with poor data quality scores), the data quality of each flow (1 best to 5 worst; click a flow to change a score with a reason), and how much the total would change with the agent’s other suggested factor. “Share of the range width” is how much of the width of the 95% range comes from each flow, not its share of the total.',
      'Scenarios: what if the company changed something. A scenario is a list of measures, each using less of a category or of chosen activities, or switching part of them to another factor (for example vans to electric). It shows the total now and with the measures, and how much each measure saves; nothing in the study is changed. Measures apply in order, and flows the new factor cannot be applied to (unit differs, no value) are listed as skipped.',
      'Raw data: every flow by stage and process, with its quantity, factor and result. “Not counted” lists the flows left out and why; click one to fix it.',
      'Export the dataset (Excel or JSON) with the audit log.',
      'Draft report: agents write a first draft of the LCA report from these results. You check and edit the proposed outline first; then each section is written and every number in it is checked against the results (numbers that could not be checked are highlighted). Then an editor agent reads the whole draft and writes an executive summary (its numbers are checked against the sections) and notes for you on the draft as a whole, such as a finding repeated in two sections; the notes are not in the Word file. A section that compares several items may include a small table; its numbers are checked too. Redraft any section, optionally with a short request such as “shorter”, then export to Word and edit it there. Closing the panel keeps the draft.',
    ],
  },
  factors: {
    title: 'Emission factors',
    what: 'The factor library: ecoinvent, the Singapore Emission Factors Registry (SEFR), literature and researcher-entered factors.',
    how: [
      'Search by words in the name, or type a code such as S0299.',
      'Pick a source to search only in it, or to list all its factors without a search word.',
      'Add a factor: name, unit, region, GWP100 and where the value comes from. It is saved as Researcher-entered (code M0001, M0002, …) and can be picked for any activity in Match & review.',
      'Each row shows the unit, region and source.',
    ],
    note: 'Factors cannot be edited or deleted, because results, exports and the audit log refer to them. If a value is wrong, add a corrected factor and pick it instead.',
  },
  ai: {
    title: 'AI evaluation',
    what: 'How far the agent can be trusted: its suggestions compared with an LCA expert’s own choices on real contracts. The same for every study.',
    how: [
      'Confidence: at 0.9 and above the first suggestion is usually right; in the overconfident bands (amber) check every suggestion.',
      'Where misses come from: many misses have the expert’s factor among the other two suggestions – open the row in Match & review.',
      'Which activities need a closer look: units with lower accuracy (amber) deserve a second look.',
      'Spreadsheets and corrections: check the columns flagged on import; each correction you make is remembered for similar activities.',
      'The Live cards are different. The first counts the review decisions saved on this system – how often reviewers kept the first suggestion in each review group, and how long a row takes.',
      'The second lists Ask answers rated with the thumbs under them. Add a rated answer to the assistant’s test set (with the tools it should use and any numbers it must give) and the evaluation script checks it every time the assistant changes; or dismiss it.',
    ],
    note: 'Apart from the Live cards, the numbers come from the evaluation scripts and change only when they are run again. They are measured on one expert’s choices, so they may be optimistic.',
  },
  studies: {
    title: 'All studies',
    what: 'Every datapoint of every project and how far it is through the four steps.',
    how: [
      'Open one to continue where it stopped.',
      'Admins can delete a study: the ⋯ button at the end of its row › Delete study…, then type its name to confirm. This removes its files, activities, decisions and results, keeps the factor library and other studies, and is recorded in the audit log. It cannot be undone.',
    ],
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
