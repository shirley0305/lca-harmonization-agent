// CRADLE 的设计规则（design tokens）：全站只用这里的颜色、字体和尺寸，页面里不再写零散的值。
// 10/23 定稿（照“舒适版”效果图）：浅灰绿底 + 白色卡片；正文 15 px、控件 40 px；
// 品牌绿只用在主按钮、当前导航和细条上；琥珀只做小面积提示（小字、圆点）；不用大块高饱和的颜色。
import type { ThemeConfig } from 'antd'

export const C = {
  pine: '#143D33', // logo 深绿：标题
  leaf: '#1F6B4E', // 主按钮、链接、已完成
  leafSoft: '#6FAF8D', // 细条、进度条（比主色浅，不抢眼）
  leafPale: '#BFDCCB', // 细条的第二档
  leafTint: '#E9F3EE', // 当前导航、选中行
  ink: '#17211C', // 正文
  soft: '#4C5852', // 次要正文
  muted: '#7F8A84', // 说明、表头
  faint: '#A9B3AF', // 还没开始、占位
  line: '#E2E7E4', // 输入框边框、表头下线
  lineSoft: '#EDF0EE', // 表格行之间、细条底
  page: '#EFF2F0', // 页面底色（卡片放在上面）
  canvas: '#F7F9F8', // 卡片里的浅底块（表头、提示条）
  surface: '#FFFFFF', // 卡片、侧栏
  amber: '#B5701C', // 需要注意（小字、圆点）
  amberTint: '#FBF1E3',
  red: '#B3261E', // 出错
  outBlue: '#2F6E8E', // 输出流（和 Process Map 一致）
  outTint: '#E8F1F6',
}

// 占比条 / 图表用：同一种绿由深到浅（第 1 个最深，给占比最大的类别）
export const SHADES = ['#4E9A74', '#8CC3A6', C.leafPale, '#DCEDE3', '#E9F2ED']

export const FONT_BODY = "Inter, system-ui, -apple-system, 'Segoe UI', sans-serif"
export const FONT_DISPLAY = "Outfit, Inter, system-ui, sans-serif"
export const FONT_MONO = "'IBM Plex Mono', ui-monospace, SFMono-Regular, monospace"

// 数字列用等宽数字，上下对齐
export const NUM: React.CSSProperties = { fontVariantNumeric: 'tabular-nums' }

// 卡片：白底、大圆角、很轻的描边 + 阴影
export const CARD: React.CSSProperties = {
  background: C.surface,
  borderRadius: 16,
  boxShadow: '0 0 0 1px rgba(20,32,26,.05), 0 1px 2px rgba(20,32,26,.04), 0 6px 20px -8px rgba(20,32,26,.10)',
}

export const antdTheme: ThemeConfig = {
  token: {
    fontFamily: FONT_BODY,
    fontSize: 15,
    colorPrimary: C.leaf,
    colorLink: C.leaf,
    colorInfo: C.leaf,
    colorSuccess: C.leaf,
    colorWarning: C.amber,
    colorError: C.red,
    // 提示条（Alert）：成功 / 提醒 / 信息都用浅底 + 细边，只有开头的小图标带颜色（10/26 修：
    // antd 按深绿自动算出的成功底色是一大块暗灰绿，违反“不用大块颜色”）；出错仍是浅红
    // 下拉框、菜单里的选项：选中浅绿、经过浅灰、选中又经过稍深一点的浅绿（10/28 修：antd 按深绿自动算出的是一块暗灰绿）
    controlItemBgActive: C.leafTint,
    controlItemBgHover: C.canvas,
    controlItemBgActiveHover: '#DCEDE3',
    colorSuccessBg: C.canvas,
    colorSuccessBorder: C.line,
    colorWarningBg: C.canvas,
    colorWarningBorder: C.line,
    colorInfoBg: C.canvas,
    colorInfoBorder: C.line,
    colorText: C.ink,
    colorTextHeading: C.ink,
    colorTextSecondary: C.muted,
    colorTextTertiary: C.faint,
    colorTextDescription: C.muted,
    colorTextPlaceholder: C.faint,
    colorBorder: C.line,
    colorBorderSecondary: C.lineSoft,
    colorSplit: C.lineSoft,
    colorBgLayout: C.page,
    borderRadius: 10,
    borderRadiusSM: 8,
    borderRadiusLG: 14,
    controlHeight: 40,
    controlHeightSM: 32,
    fontFamilyCode: FONT_MONO,
  },
  components: {
    Layout: { bodyBg: C.page, siderBg: C.surface },
    Table: {
      headerBg: C.canvas,
      headerColor: C.soft,
      headerSplitColor: 'transparent',
      rowHoverBg: '#F8FAF9',
      borderColor: C.lineSoft,
      cellPaddingBlock: 13,
      cellPaddingBlockSM: 10,
      fontSize: 14,
    },
    Tabs: { itemColor: C.soft, itemSelectedColor: C.leaf, inkBarColor: C.leaf, titleFontSize: 15 },
    Segmented: { itemSelectedColor: C.leaf, trackBg: C.page, borderRadius: 10 },
    Button: {
      primaryShadow: '0 1px 2px rgba(20,61,51,.25)',
      defaultShadow: 'none',
      defaultColor: C.leaf,
      defaultBorderColor: '#C9D5CE',
      fontWeight: 500,
      paddingInline: 16,
    },
    Progress: { defaultColor: C.leafSoft, remainingColor: C.lineSoft },
    Typography: { titleMarginBottom: 0, titleMarginTop: 0 },
    Form: { labelColor: C.ink, labelFontSize: 14, verticalLabelPadding: '0 0 6px' },
    Select: { optionSelectedBg: C.leafTint },
  },
}

// “?” 说明用的悬停卡片：白底、细边、柔和阴影，宽度有上限（10/28 统一：以前字段旁是 antd 默认黑底，节标题旁是白色弹出卡片）
export const HELP_TIP = {
  color: C.surface,
  placement: 'bottomLeft' as const,
  styles: {
    container: {
      color: C.soft,
      fontSize: 13.5,
      lineHeight: 1.6,
      maxWidth: 340,
      padding: '10px 14px',
      border: `1px solid ${C.line}`,
      borderRadius: 10,
      boxShadow: '0 6px 16px rgba(20, 61, 51, 0.08)',
    },
  },
}
