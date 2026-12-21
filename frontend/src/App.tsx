import { useCallback, useEffect, useRef, useState } from 'react'
import { Alert, ConfigProvider, Drawer, Layout } from 'antd'
import { fetchHealth, getDashboard, type DashboardRow, type Datapoint, type HealthStatus } from './api'
import CradleLogo from './CradleLogo'
import DashboardPage from './DashboardPage'
import FactorsPage from './FactorsPage'
import AiEvaluationPage from './AiEvaluationPage'
import GoalScopePage from './GoalScopePage'
import AskLauncher from './AskLauncher'
import AskPanel from './AskPanel'
import Guide from './Guide'
import Icon, { type IconName } from './Icon'
import OverviewPage from './OverviewPage'
import RecentActivity from './RecentActivity'
import ResultsPage from './ResultsPage'
import ReviewPage from './ReviewPage'
import StudyBar from './StudyBar'
import UploadPage from './UploadPage'
import type { Page } from './pages'
import { antdTheme, C, CARD } from './theme'
import { Card, ContinueButton, NoStudy, PageHeader } from './ui'
import AccountMenu from './AccountMenu'
import UsersPage from './UsersPage'
import { useUser } from './user'
import { lastPage, rememberPage } from './remember'
import { watchInputs } from './notALogin'

const { Sider, Content } = Layout

// 页面框架（系统名 CRADLE；10/23 照“舒适版”效果图）：
// 左边白色侧栏——研究卡片（上层 All studies、下层当前研究，点开切换）、Overview、LCA 四步（带图标；完成打勾、Review 显示待审数）、细线下 Emission factors、Guide；研究问答 Ask 是右下角浮动按钮；
// 右边浅灰绿底——各页（页头和内容由各页自己画）。10/31 起没有顶栏：账号在侧栏左下角（AccountMenu）。

const TITLES: Record<Page, string> = {
  overview: 'Overview',
  goal: 'Goal & Scope',
  inventory: 'Inventory',
  review: 'Match & review',
  results: 'Results',
  factors: 'Emission factors',
  ai: 'AI evaluation',
  studies: 'All studies',
  users: 'Users',
}

const STEPS: { page: Page; icon: IconName }[] = [
  { page: 'goal', icon: 'target' },
  { page: 'inventory', icon: 'inventory' },
  { page: 'review', icon: 'review' },
  { page: 'results', icon: 'results' },
]

// 侧栏每一步是否做完（打勾），数字和 Dashboard 同一来源（GET /dashboard）
function stepDone(page: Page, row: DashboardRow | undefined): boolean {
  if (!row) return false
  switch (page) {
    case 'goal':
      return row.goal_scope_complete
    case 'inventory':
      return row.activities > 0 && row.matched === row.activities
    case 'review':
      return row.matched > 0 && row.to_review === 0
    case 'results':
      return !!row.headline && row.headline.counted > 0 && row.headline.counted === row.headline.flows
    default:
      return false
  }
}

function NavItem({
  active,
  onClick,
  icon,
  title,
  done,
  count,
}: {
  active: boolean
  onClick: () => void
  icon: IconName
  title: string
  done?: boolean
  count?: number
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-current={active ? 'page' : undefined}
      className="cradle-nav"
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: 10, // 12/16：12 → 10，侧栏最窄（240 px）时 “Match & review” 加待审数也放得下一行
        width: '100%',
        textAlign: 'left',
        border: 0,
        borderRadius: 10,
        background: active ? C.leafTint : 'transparent',
        color: active ? C.leaf : C.soft,
        fontFamily: 'inherit',
        fontWeight: active ? 600 : 400,
        fontSize: 15,
        padding: '10px 12px',
        marginBottom: 2,
        cursor: 'pointer',
      }}
    >
      <Icon name={icon} size={19} />
      {/* 12/16 用户：Match & review 要一行；侧栏太窄放不下时省略，悬停看全名 */}
      <span title={title} style={{ flex: 1, minWidth: 0, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
        {title}
      </span>
      {count ? (
        <span
          aria-label={`${count} to review`}
          style={{
            minWidth: 24,
            height: 22,
            padding: '0 6px',
            borderRadius: 11,
            background: C.lineSoft,
            color: C.soft,
            fontSize: 12,
            fontWeight: 600,
            display: 'grid',
            placeItems: 'center',
          }}
        >
          {count}
        </span>
      ) : done ? (
        <span style={{ color: C.leaf, display: 'flex' }} aria-label="done">
          <Icon name="check" size={16} stroke={2.2} />
        </span>
      ) : null}
    </button>
  )
}

function SectionLabel({ children }: { children: string }) {
  return <div style={{ fontSize: 12.5, fontWeight: 600, color: C.muted, padding: '0 12px', margin: '22px 0 8px' }}>{children}</div>
}

// 侧栏顶部的研究切换卡片：显示当前 datapoint 和项目；点开是项目 / datapoint 的选择和新建（StudyBar）
function StudySwitcher({
  datapoint,
  projectName,
  children,
}: {
  datapoint: Datapoint | null
  projectName?: string
  children: React.ReactNode
}) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  // 点到外面就收起（下拉框的选项、新建对话框是挂在页面最外层的，不算外面）
  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      const t = e.target as Element
      if (ref.current?.contains(t) || t.closest?.('.ant-select-dropdown, .ant-modal-root')) return
      setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [open])
  // 换了 datapoint 就收起
  const shownId = datapoint?.id
  const [lastId, setLastId] = useState(shownId)
  if (shownId !== lastId) {
    setLastId(shownId)
    setOpen(false)
  }
  return (
    <div ref={ref} style={{ position: 'relative' }}>
      <button
        type="button"
        aria-expanded={open}
        aria-label="Switch study"
        onClick={() => setOpen((o) => !o)}
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 10,
          width: '100%',
          textAlign: 'left',
          border: 0,
          background: C.surface,
          borderRadius: '0 0 13px 13px',
          padding: '12px 11px',
          cursor: 'pointer',
          fontFamily: 'inherit',
          fontSize: 'inherit',
        }}
      >
        <span style={{ flex: 1, minWidth: 0 }}>
          <span
            title={datapoint?.name}
            style={{ display: 'block', fontWeight: 600, color: C.ink, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
          >
            {datapoint?.name ?? 'Choose a study'}
          </span>
          <span
            title={projectName ?? undefined}
            style={{ display: 'block', fontSize: 12.5, color: C.muted, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
          >
            {projectName ?? 'Project and datapoint'}
          </span>
        </span>
        <span style={{ color: C.muted, display: 'flex', transform: open ? 'rotate(180deg)' : undefined }}>
          <Icon name="chevron" size={16} />
        </span>
      </button>
      {/* 一直挂着（只是藏起来）：StudyBar 负责读项目和 datapoint 列表并选中第一个 */}
      <div
        style={{
          ...CARD,
          display: open ? 'block' : 'none',
          position: 'absolute',
          top: 'calc(100% + 8px)',
          left: 0,
          right: 0,
          zIndex: 20,
          padding: 12,
          borderRadius: 14,
          boxShadow: '0 0 0 1px rgba(20,32,26,.06), 0 12px 32px -8px rgba(20,32,26,.22)',
        }}
      >
        {children}
      </div>
    </div>
  )
}

const OVERVIEW_SUBTITLE = 'Where the study stands: the next step, the four LCA steps and the main results.'

function App() {
  // state：当前页面、选中的 datapoint、后端状态……state 一变，界面自动重新显示
  const { user } = useUser()
  const [page, setPage] = useState<Page>(lastPage) // 12/21：刷新后回到上次的页面
  // Dashboard 点 Open：让 StudyBar 选中那个 datapoint（再切到它的下一步，见 openFromDashboard）
  const [openRequest, setOpenRequest] = useState<{ projectId: number; datapointId: number; key: number } | null>(
    null,
  )
  const [health, setHealth] = useState<HealthStatus>('checking')
  const [datapoint, setDatapoint] = useState<Datapoint | null>(null)
  // 每次保存 Goal & Scope、导入文件、审核后加 1 → StudyBar 重新读列表、侧栏重新读各步状态
  const [refreshKey, setRefreshKey] = useState(0)
  const [rows, setRows] = useState<DashboardRow[]>([])
  const [guideOpen, setGuideOpen] = useState(false)
  const [askOpen, setAskOpen] = useState(false) // 研究问答（C1）：任何一页都能打开
  const [activityOpen, setActivityOpen] = useState(false) // “全部最近操作”抽屉
  // 从结果页的完整性列表点一条 flow：跳到审核页（或导入页）并定位到它
  const [focusActivity, setFocusActivity] = useState<number | null>(null)
  const changed = useCallback(() => setRefreshKey((k) => k + 1), [])
  // 12/19 在 Ask 里确认 / 撤销了 Agent 的提议：审核页重新读表格（侧栏数字跟着 refreshKey 更新）
  const [askChange, setAskChange] = useState(0)
  const askChanged = useCallback(() => {
    setAskChange((k) => k + 1)
    changed()
  }, [changed])

  const go = useCallback((p: Page) => {
    setFocusActivity(null)
    setPage(p)
    window.scrollTo?.(0, 0)
  }, [])
  const openFlow = useCallback((activityId: number, step: 'upload' | 'review') => {
    setFocusActivity(activityId)
    setPage(step === 'upload' ? 'inventory' : 'review')
  }, [])
  const openFromDashboard = useCallback((row: DashboardRow, step: number) => {
    setOpenRequest({ projectId: row.project_id, datapointId: row.datapoint_id, key: Date.now() })
    setFocusActivity(null)
    setPage(STEPS[step]?.page ?? 'overview')
  }, [])
  // useCallback：保证传给 StudyBar 的函数不会每次重新创建（否则它的 useEffect 会反复触发）
  const handleSelect = useCallback((d: Datapoint | null) => setDatapoint(d), [])

  useEffect(() => rememberPage(page), [page])
  // 12/21：登录后的普通输入框都告诉密码管理器“不是登录框”（见 notALogin.ts）
  useEffect(() => watchInputs(), [])

  // 页面第一次显示时，调用一次后端健康检查
  useEffect(() => {
    fetchHealth().then(setHealth)
  }, [])

  // 侧栏各步的状态：换 datapoint、换页面、保存或导入后重新读
  useEffect(() => {
    if (!datapoint) return
    let active = true
    getDashboard()
      .then((r) => active && setRows(r))
      .catch(() => active && setRows([]))
    return () => {
      active = false
    }
  }, [datapoint, page, refreshKey])
  const row = rows.find((r) => r.datapoint_id === datapoint?.id)

  const needStudy = <NoStudy />
  const dpKey = datapoint?.id ?? 'none' // 换 datapoint 时整页重建，不残留上一个的内容

  return (
    <ConfigProvider theme={antdTheme}>
      <Layout style={{ minHeight: '100vh' }}>
        <Sider
          // 侧栏宽度随窗口变化：小窗口 240，大屏最宽 296（10/30：小屏和全屏比例都协调；加宽让研究下拉里的 project 名放得下）
          width="clamp(240px, 17vw, 296px)"
          style={{ boxShadow: `1px 0 0 ${C.line}`, position: 'sticky', top: 0, height: '100vh', overflow: 'auto', zIndex: 5 }}
        >
          <div style={{ display: 'flex', flexDirection: 'column', minHeight: '100vh', padding: '0 16px 20px' }}>
            {/* 系统名 CRADLE（10/21 定）：取自 LCA 的 cradle-to-grave */}
            <div style={{ padding: '24px 10px 22px' }}>
              <CradleLogo height={28} />
            </div>
            {/* 10/30：研究卡片分两层——上层小字 All studies（上一级：全部研究），下层当前研究（点开切换）。上下级一眼看得出 */}
            <div style={{ borderRadius: 14, boxShadow: `inset 0 0 0 1px ${C.line}`, padding: 1, background: C.surface }}>
              <button
                type="button"
                onClick={() => go('studies')}
                aria-current={page === 'studies' ? 'page' : undefined}
                className="cradle-nav"
                style={{ display: 'flex', alignItems: 'center', gap: 12, width: '100%', border: 0, background: page === 'studies' ? C.leafTint : C.canvas, cursor: 'pointer', padding: '8px 11px', borderRadius: '13px 13px 0 0', borderBottom: `1px solid ${C.lineSoft}`, fontFamily: 'inherit', fontSize: 13, fontWeight: page === 'studies' ? 600 : 500, color: page === 'studies' ? C.leaf : C.muted }}
              >
                {/* 10/30 用户：不要图标；文字和下面的研究名左对齐 */}
                <span style={{ flex: 1, textAlign: 'left' }}>All studies</span>
                <span style={{ display: 'flex', color: page === 'studies' ? C.leaf : C.faint }}><Icon name="arrow" size={12} /></span>
              </button>
              <StudySwitcher datapoint={datapoint} projectName={row?.project_name}>
                <StudyBar onSelect={handleSelect} refreshKey={refreshKey} request={openRequest} onCreated={() => go('inventory')} />
              </StudySwitcher>
            </div>
            <div style={{ height: 10 }} />
            <NavItem icon="home" title="Overview" active={page === 'overview'} onClick={() => go('overview')} />
            <SectionLabel>LCA steps</SectionLabel>
            <nav aria-label="LCA steps">
              {STEPS.map((s) => (
                <NavItem
                  key={s.page}
                  icon={s.icon}
                  title={TITLES[s.page]}
                  active={page === s.page}
                  done={stepDone(s.page, row)}
                  count={s.page === 'review' ? row?.to_review : undefined}
                  onClick={() => go(s.page)}
                />
              ))}
            </nav>
            {/* 11/3：Library 只有一项，不再单独一个分区标题；一条细线和四步隔开。侧栏列表只放“去哪一页” */}
            <div style={{ height: 1, background: C.lineSoft, margin: '12px 8px' }} />
            <NavItem icon="book" title="Emission factors" active={page === 'factors'} onClick={() => go('factors')} />
            {/* 12/20：AI evaluation——Agent 的建议能信到什么程度（评估结果，和哪份研究无关） */}
            <NavItem icon="gauge" title="AI evaluation" active={page === 'ai'} onClick={() => go('ai')} />
            <div style={{ flex: 1, minHeight: 24 }} />
            <NavItem icon="help" title="Guide" active={guideOpen} onClick={() => setGuideOpen(true)} />
            {/* 10/31：账号放侧栏左下角（姓名、角色；点开：Manage users（管理员）、改密码、退出） */}
            <div style={{ height: 1, background: C.line, margin: '10px 4px' }} />
            <AccountMenu onManageUsers={() => go('users')} />
          </div>
        </Sider>
        {/* 左右留白随窗口变化（24–56 px）；内容区最宽 1440，在侧栏右边居中，全屏时左右留白一样（10/30）；底部留 104 px，滚到底时最后一行露在 Ask 浮动按钮上面（11/3） */}
        <Content style={{ padding: '0 clamp(24px, 3.2vw, 56px) 104px', flex: 1, minWidth: 0 }}>
          <div style={{ maxWidth: 1440, margin: '0 auto' }}>
            {/* 10/31：账号挪到侧栏左下角，顶栏去掉（以前只剩一个头像，右上角空）；留一点上边距，页面标题和 logo 差不多齐 */}
            <div style={{ height: 28 }} />

            {health === 'error' && (
              <Alert
                style={{ marginBottom: 20 }}
                type="error"
                showIcon
                title="Backend not reachable — is the FastAPI server running on port 8000?"
              />
            )}

            {page === 'overview' &&
              (datapoint ? (
                <OverviewPage
                  key={dpKey}
                  datapoint={datapoint}
                  row={row}
                  refreshKey={refreshKey}
                  go={go}
                  onViewActivity={() => setActivityOpen(true)}
                />
              ) : (
                <>
                  <PageHeader title="Overview" subtitle={OVERVIEW_SUBTITLE} />
                  {needStudy}
                </>
              ))}
            {page === 'goal' && (
              <>
                <PageHeader
                  title="Goal & Scope"
                  subtitle="Define what is studied: the functional unit, the life cycle stages and the impact categories."
                  actions={<ContinueButton label="Continue to Inventory" onClick={() => go('inventory')} disabled={!datapoint} />}
                />
                {datapoint ? (
                  <Card padding="28px 28px 28px">
                    <GoalScopePage
                      key={dpKey}
                      datapointId={datapoint.id}
                      onSaved={changed}
                      hasActivities={row ? row.activities > 0 : undefined}
                      onImport={() => go('inventory')}
                    />
                  </Card>
                ) : (
                  needStudy
                )}
              </>
            )}
            {page === 'inventory' && (
              <UploadPage key={dpKey} datapoint={datapoint} onImported={changed} go={go} />
            )}
            {page === 'review' && (
              <ReviewPage key={dpKey} datapoint={datapoint} focusActivityId={focusActivity} onChanged={changed} go={go} reloadKey={askChange} />
            )}
            {page === 'results' && <ResultsPage key={dpKey} datapoint={datapoint} onOpenFlow={openFlow} go={go} />}
            {page === 'factors' && <FactorsPage />}
            {page === 'ai' && <AiEvaluationPage />}
            {page === 'users' && user.role === 'admin' && <UsersPage />}
            {page === 'studies' && (
              <>
                <PageHeader
                  title="All studies"
                  subtitle="Every datapoint and how far it is through the four LCA steps. Open one to continue where it stopped."
                />
                {/* 10/30：上下左右留白一致（原来顶部只有 8，说明文字贴着卡片上边） */}
                <Card padding="20px 24px 12px">
                  <DashboardPage
                    onOpen={openFromDashboard}
                    refreshKey={`${refreshKey}-${datapoint?.id ?? ''}`}
                    onDeleted={changed}
                  />
                </Card>
              </>
            )}
          </div>
        </Content>
      </Layout>

      <Drawer open={guideOpen} onClose={() => setGuideOpen(false)} title="Guide" size={440}>
        <Guide page={page} />
      </Drawer>
      {/* 研究问答（C1）入口：页面右下角的浮动按钮（11/3 用户选方案 B：面板从右边出来，按钮也在右边）；面板打开时藏起来 */}
      {!askOpen && <AskLauncher onOpen={() => setAskOpen(true)} />}
      {/* 研究问答：关掉再打开对话还在；换 datapoint 时重新开始（key） */}
      <Drawer
        open={askOpen}
        onClose={() => setAskOpen(false)}
        size={520}
        // 11/6 用户：关闭按钮放右上角（常见做法），只改这个面板
        closable={{ placement: 'end' }}
        title={
          <div>
            <div>Ask about this study</div>
            {/* 11/6：只写 “L5” 看不出是什么 → “Study · L5” */}
            <div style={{ fontSize: 13, fontWeight: 400, color: C.muted, marginTop: 4 }}>
              {datapoint ? `Study · ${datapoint.name}` : 'No study chosen'}
            </div>
          </div>
        }
        // 11/6：遮罩浅一些（默认太暗，像整页被挡住），后面的页面隐约可见
        styles={{ body: { display: 'flex', flexDirection: 'column' }, mask: { background: 'rgba(23, 33, 28, 0.22)' } }}
      >
        <AskPanel key={dpKey} datapoint={datapoint} page={page} onChanged={askChanged} />
      </Drawer>
      <Drawer open={activityOpen} onClose={() => setActivityOpen(false)} title="Activity" size={520} destroyOnHidden>
        {datapoint && <RecentActivity datapointId={datapoint.id} refreshKey={refreshKey} full />}
      </Drawer>
    </ConfigProvider>
  )
}

export default App
