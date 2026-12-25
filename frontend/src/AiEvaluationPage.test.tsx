import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import AiEvaluationPage from './AiEvaluationPage'
import { fakeBackend } from './testUtils'

// 12/20：AI evaluation 页——数字和结论都来自评估结果；没测过的项显示要跑的命令，不显示假数字
const FULL = {
  model: 'deepseek-flash',
  calibration: {
    date: '2026-12-20',
    activities: 361,
    top1_accuracy: 0.673,
    auroc: 0.86,
    ece: 0.147,
    target: 0.9,
    lowest_threshold_meeting_target: 0.88,
    bins: [
      { range: [0, 0.6], n: 50, mean_confidence: 0.485, accuracy: 0.32, ci95: [0.21, 0.46] },
      { range: [0.6, 0.7], n: 28, mean_confidence: 0.627, accuracy: 0.214, ci95: [0.1, 0.4] },
      { range: [0.7, 0.8], n: 48, mean_confidence: 0.734, accuracy: 0.312, ci95: [0.2, 0.45] },
      { range: [0.9, 0.95], n: 79, mean_confidence: 0.908, accuracy: 0.899, ci95: [0.81, 0.95] },
    ],
    thresholds: [{ threshold: 0.9, share: 0.457, n: 165, accuracy: 0.945 }],
  },
  badcases: {
    model: 'deepseek',
    activities: 362,
    wrong_top1: 119,
    causes: {
      retrieval_miss: { n: 31, share_of_wrong: 0.26 },
      ranked_out: { n: 40, share_of_wrong: 0.336 },
      near_miss: { n: 47, share_of_wrong: 0.395 },
      declined: { n: 1, share_of_wrong: 0.008 },
    },
    confident_wrong: { threshold: 0.9, n: 9, share_of_confident: 0.055 },
    by_unit: {
      energy: { activities: 66, top1_accuracy: 0.98, retrieval_miss: 0, ranked_out: 0, near_miss: 1, declined: 0 },
      mass: { activities: 119, top1_accuracy: 0.52, retrieval_miss: 16, ranked_out: 20, near_miss: 21, declined: 0 },
      money: { activities: 9, top1_accuracy: 1, retrieval_miss: 0, ranked_out: 0, near_miss: 0, declined: 0 },
    },
    by_industry: {},
    hard_for_all_models: { models: ['openai', 'qwen'], n: 93, share_of_wrong: 0.78 },
  },
  harmonization: {
    tables: 300,
    header_row_found: 1,
    columns: { wrong_and_not_flagged: 0, total: 2000 },
    import_without_any_review: { tables_fully_correct: 0.333 },
    import_after_fixing_flagged_columns: { tables_fully_correct: 1 },
    columns_to_check_per_table: 2.21,
  },
  run_costs: { runs: 2, by_kind: {}, estimate_for_70_activities: { seconds: 188, tokens: 137620 } },
  memory: {
    learning_curve: {
      test_activities: 71,
      contracts: 24,
      points: [
        { contracts_reviewed: 0, activities: 71, top1: 63.4, top3: 76.1 },
        { contracts_reviewed: 1, activities: 71, top1: 73.2, top3: 80.3 },
        { contracts_reviewed: 24, activities: 71, top1: 77.5, top3: 84.5 },
      ],
    },
    industry_transfer: {
      cleaning: { without_memory: { activities: 167, top1: 59.3, top3: 76.6 }, memory_from_other_industries: { activities: 167, top1: 61.1, top3: 76.6 } },
      date: '2026-12-20',
    },
  },
}

afterEach(() => vi.unstubAllGlobals())

describe('AiEvaluationPage', () => {
  it('shows the headline numbers from the evaluation', async () => {
    fakeBackend({ 'GET /api/v1/ai-evaluation': FULL })
    render(<AiEvaluationPage />)
    const top1 = await screen.findByRole('region', { name: 'First suggestion matches the expert' })
    expect(within(top1).getByText('67%')).toBeInTheDocument()
    expect(within(top1).getByText('80% within the top 3')).toBeInTheDocument() // (362 − 119 + 47) / 362
    expect(screen.getByText('94.5%')).toBeInTheDocument()
    expect(screen.getByText('~3 min')).toBeInTheDocument()
    expect(screen.getByText(/Model deepseek-flash · measured 2026-12-20/)).toBeInTheDocument()
  })

  it('writes what each result means from the numbers themselves', async () => {
    fakeBackend({ 'GET /api/v1/ai-evaluation': FULL })
    render(<AiEvaluationPage />)
    const confidence = await screen.findByRole('region', { name: 'Can the confidence be trusted?' })
    expect(within(confidence).getByText(/Between 0.6 and 0.8 the agent is overconfident/)).toBeInTheDocument()
    expect(within(confidence).getByText(/lists them under Quick confirm/)).toBeInTheDocument()
    // 12/23 合并成一张：错在哪一步 + 按单位
    const errors = screen.getByRole('region', { name: 'Where does it go wrong?' })
    expect(within(errors).getByText(/78% of the misses are wrong for every model tested \(3\)/)).toBeInTheDocument()
    expect(within(errors).getByText('Weight (kg)')).toBeInTheDocument()
    expect(within(errors).queryByText('Money (USD, SGD)')).not.toBeInTheDocument() // 少于 30 条的组不列
    expect(within(errors).getByText(/Look harder at weight \(kg\) \(52%\)/)).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Are messy spreadsheets read correctly?' })).not.toBeInTheDocument()
    expect(screen.getByText('in 300 messy test tables; check the ~2 flagged per table')).toBeInTheDocument()
    const learning = screen.getByRole('region', { name: 'Does it learn from your corrections?' })
    expect(within(learning).getByText(/Most of the gain comes after the first reviewed contract/)).toBeInTheDocument()
    expect(within(learning).getByText('Cleaning')).toBeInTheDocument()
  })

  it('says what to run when a result has not been measured yet', async () => {
    fakeBackend({
      'GET /api/v1/ai-evaluation': { model: null, calibration: null, badcases: null, harmonization: null, run_costs: null, memory: null },
    })
    render(<AiEvaluationPage />)
    expect(await screen.findByText('uv run scripts/evaluate_calibration.py')).toBeInTheDocument()
    expect(screen.getByText('uv run scripts/evaluate_matching.py --learning-curve')).toBeInTheDocument()
    expect(screen.getAllByText('–').length).toBeGreaterThanOrEqual(4) // 四个关键数字都没有
  })

  it('shows an error when the results cannot be loaded', async () => {
    fakeBackend({})
    render(<AiEvaluationPage />)
    expect(await screen.findByText('Not found')).toBeInTheDocument()
  })

  it('compares the report drafting settings and says what the current one saves', async () => {
    // 12/21：报告草稿的三种写作设置（演示研究上的核对结果和花费）
    fakeBackend({
      'GET /api/v1/ai-evaluation': {
        model: null, calibration: null, badcases: null, harmonization: null, run_costs: null, memory: null,
        report: {
          runs: 3,
          study: 'demo study',
          current: 'fast_draft',
          settings: {
            thinking_on: { numbers: 281, flagged: 0, tokens_median: 32033, llm_seconds_median: 67.7 },
            thinking_off: { numbers: 251, flagged: 5, tokens_median: 22441, llm_seconds_median: 19.3 },
            fast_draft: { numbers: 260, flagged: 0, tokens_median: 23423, llm_seconds_median: 26.6 },
          },
        },
      },
    })
    render(<AiEvaluationPage />)
    const card = await screen.findByRole('region', { name: 'Report drafts: are the numbers right, and at what cost?' })
    expect(within(card).getByText('5 of 251')).toBeInTheDocument()
    expect(within(card).getByText('· current')).toBeInTheDocument()
    expect(within(card).getByText(/uses 27% fewer tokens and 61% less LLM time than reasoning throughout/)).toBeInTheDocument()
    expect(within(card).getByText(/every number was found in the results/)).toBeInTheDocument()
  })

  it('says how many report numbers could not be found when there are some', async () => {
    fakeBackend({
      'GET /api/v1/ai-evaluation': {
        model: null, calibration: null, badcases: null, harmonization: null, run_costs: null, memory: null,
        report: {
          runs: 8,
          current: 'fast_draft',
          settings: {
            thinking_on: { numbers: 751, flagged: 1, tokens_median: 37852, llm_seconds_median: 76.1 },
            fast_draft: { numbers: 663, flagged: 1, tokens_median: 24273.5, llm_seconds_median: 33 },
          },
        },
      },
    })
    render(<AiEvaluationPage />)
    const card = await screen.findByRole('region', { name: 'Report drafts: are the numbers right, and at what cost?' })
    expect(within(card).getByText(/36% fewer tokens and 57% less LLM time/)).toBeInTheDocument()
    expect(within(card).getByText(/1 of 663 numbers could not be found \(reasoning throughout: 1 of 751\)/)).toBeInTheDocument()
    expect(within(card).getByText('24,274')).toBeInTheDocument()
  })

  it('shows how the suggestions are used on this system, live, and holds back with few rows', async () => {
    // 12/23 使用指标：现算（Live），按结果四类、按审核分组三档；行太少时不下结论
    const usage = {
      decided_rows: 214, studies: 3, waiting_rows: 20,
      outcomes: { kept_first: 167, picked_other: 24, searched_or_entered: 15, no_suitable: 8 },
      by_group: { quick: { rows: 120, kept_first: 115 }, compare: { rows: 52, kept_first: 32 }, careful: { rows: 42, kept_first: 20 } },
      decisions: 230, in_batches: 133, reopened: 3, seconds_per_single_row: 25, timed_rows: 80,
    }
    const none = { model: null, calibration: null, badcases: null, harmonization: null, run_costs: null, memory: null }
    fakeBackend({ 'GET /api/v1/ai-evaluation': none, 'GET /api/v1/ai-evaluation/usage': usage })
    const { unmount } = render(<AiEvaluationPage />)
    const card = await screen.findByRole('region', { name: 'How are the suggestions used on this system?' })
    expect(within(card).getByText('● Live.')).toBeInTheDocument()
    expect(within(card).getByText('78%')).toBeInTheDocument() // 167 / 214
    expect(within(card).getByText('96% · 120 rows')).toBeInTheDocument()
    expect(within(card).getByText('~25 s')).toBeInTheDocument()
    expect(within(card).getByText(/kept 96% of the Quick confirm suggestions/)).toBeInTheDocument()
    expect(within(card).getByText(/Most changes come from the other two groups/)).toBeInTheDocument()
    unmount()

    fakeBackend({
      'GET /api/v1/ai-evaluation': none,
      'GET /api/v1/ai-evaluation/usage': { ...usage, decided_rows: 11, seconds_per_single_row: null },
    })
    render(<AiEvaluationPage />)
    const few = await screen.findByRole('region', { name: 'How are the suggestions used on this system?' })
    expect(within(few).getByText(/Only 11 reviewed rows so far. Review at least 30 \(19 more\), with rows in all three/)).toBeInTheDocument()
    expect(within(few).getByText('Time per row: not enough one-by-one decisions yet')).toBeInTheDocument()
    cleanup()

    // 够 30 行但全在快速确认档（演示库就是这样）：只说快速确认，另外两档说还太少
    fakeBackend({
      'GET /api/v1/ai-evaluation': none,
      'GET /api/v1/ai-evaluation/usage': {
        ...usage,
        decided_rows: 33,
        by_group: { quick: { rows: 33, kept_first: 33 }, compare: { rows: 0, kept_first: 0 }, careful: { rows: 0, kept_first: 0 } },
      },
    })
    render(<AiEvaluationPage />)
    const one = await screen.findByRole('region', { name: 'How are the suggestions used on this system?' })
    expect(within(one).getByText(/kept 100% of the Quick confirm/)).toBeInTheDocument()
    expect(within(one).getByText(/Compare the options and Careful review have fewer than 10 reviewed rows/)).toBeInTheDocument()
    cleanup()

    // 还没人审核：说去哪里审，不写 “0 studies, 0 rows”
    fakeBackend({ 'GET /api/v1/ai-evaluation': none, 'GET /api/v1/ai-evaluation/usage': { ...usage, decided_rows: 0, studies: 0 } })
    render(<AiEvaluationPage />)
    const empty = await screen.findByRole('region', { name: 'How are the suggestions used on this system?' })
    expect(within(empty).getByText(/No factor suggestions have been reviewed yet. Accept, change or reject suggestions in Match & review/)).toBeInTheDocument()
    expect(within(empty).queryByText(/0 studies/)).not.toBeInTheDocument()
  })
})
