# CLSA_EQD UI 设计范式

改界面或做图前先读本文。颜色只从 [`utils/brand.ts`](../utils/brand.ts) 取。禁止在组件里新造 hex。

品牌依据：CLSA Brand Guidelines（Blue `#000066`、Yellow `#FFF100`、White）与 CITIC/CLSA Logo guideline（Red `#D20A10`、Ink `#1C1C1B`）。

## 颜色

| Token | Hex | 用途 |
|---|---|---|
| `BRAND.blue` | `#000066` | 顶栏、主按钮、标题、主序列、多头/盈利 |
| `BRAND.yellow` | `#FFF100` | 选中底、高亮点、面积填充、Logo 黄 |
| `BRAND.yellowStroke` | `#A68400` | 品牌黄在白底上的细线。`#FFF100` 对比约 1.2:1，细线看不清 |
| `BRAND.citicRed` | `#D20A10` | 空头/亏损、风险数字、Put、对照序列 |
| `BRAND.ink` | `#1C1C1B` | 正文、轴标签、第五条对照序列 |
| `BRAND.white` | `#FFFFFF` | 卡片与图表面 |
| `BRAND.navy40` | `#6666B3` | 第四条对照序列（浅海军蓝，与主 navy 明度差足够） |

旧色 `#EAB308`、`#E20000` 已废弃。不要引入绿、青、紫、橙。

`navy80` / `navy60` / `navy20` 只用于色带、面积和热力填充。它们和主 navy 太近，不能当作同一张图里的对等曲线。

语义：

- 多 / 盈利 / Call：`SEMANTIC.long`
- 空 / 亏损 / Put：`SEMANTIC.short`
- 高亮 / 选中：`SEMANTIC.highlight` 作底，文字用 `BRAND.blue`

## 字体

- 英文：Lato
- 中文：Noto Sans SC
- 数字：`tabular-nums` / `font-mono`

Logo 用现有横版 `/citic-clsa-logo.png`。不改形、不加阴影、不另做 lock-up。

## 布局与控件

页面：`UI.page`。顶栏：`UI.header`。内容卡片：白底、浅灰边、`rounded-lg`。

标题：`UI.title`。说明文字：`UI.subtitle`。

按钮：

- 主操作：`UI.btnPrimary`
- 强调 / 当前 Tab：`UI.btnAccent`
- 危险：`UI.btnDanger`

分段开关：容器 `UI.segmentWrap`，选中 `UI.segmentOn` 或白底 navy 字，未选 `UI.segmentOff`。

输入：`UI.input`。正数 `UI.pos`，负数 `UI.neg`。

禁用：降低透明度，保持原色，不要换成灰色新色相。

## 图表

1. 从 `utils/brand.ts` 导入 `BRAND`、`CHART_SERIES`、`seriesColor`、`seriesDash`、`CHART_GRID`、`CHART_TOOLTIP`、`COLORSCALE_*`。
2. 主序列 `BRAND.blue`。对照序列按 `CHART_SERIES` 取色：海军蓝、中信红、品牌黄、浅海军蓝、墨色。黄和红必须参与做图，不能把多条曲线都收成海军蓝明度阶梯。
3. 同一张图里的对等曲线必须色相不同。禁止用 `navy80` 对 `blue`、`navy60` 对 `navy40` 这种近色。
4. 序列数超过 `CHART_SERIES.length` 时，继续用 `seriesColor(i)`，并用 `seriesDash(i)` 换线型。不要另写一套私有调色板。
5. Call / 多：navy。Put / 空：citicRed。单图只有多空两条时仍按这个语义。
6. 细线用 `BRAND.yellowStroke`。`BRAND.yellow`（`#FFF100`）用于点、填充、高亮，以及线宽 ≥ 3 的强调线。
7. 网格 `CHART_GRID`，轴与刻度 `CHART_AXIS`，tooltip `CHART_TOOLTIP`。
8. 三维面：`COLORSCALE_NAVY` 或 `COLORSCALE_HIGHLIGHT`。正负风险面：`COLORSCALE_DIVERGING`。
9. 必须给横轴变量名。轴标题、图例用 ink / muted。

Recharts 示例：

```tsx
import { BRAND, CHART_GRID, CHART_TOOLTIP, seriesColor, seriesDash } from '../../utils/brand';

<CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID} />
<Line dataKey="nav" stroke={BRAND.blue} strokeWidth={2} dot={false} />
<Line
  dataKey="peer"
  stroke={seriesColor(1)}
  strokeDasharray={seriesDash(1)}
  strokeWidth={1.5}
  dot={false}
/>
<Tooltip contentStyle={CHART_TOOLTIP} />
```

Plotly 示例：

```tsx
import { BRAND, COLORSCALE_NAVY } from '../../utils/brand';

colorscale: COLORSCALE_NAVY
marker: { color: BRAND.citicRed }
highlightcolor: BRAND.yellow
line: { color: BRAND.yellowStroke }
```

## QIS

`components/dashboard/qisTheme.ts` 从 `BRAND` 导出。新图优先 `BRAND` / `CHART_SERIES` / `seriesColor`。

- `QIS.gold`：高亮底
- `QIS.goldStroke`：黄线
- `QIS.green`：现在是品牌黄线，用来和 navy 主序列区分。不要再把它设回 navy
- `QIS_OVERLAY` 等于 `CHART_SERIES`

## 禁止

- 组件内写死 `#EAB308`、`#E20000`、`#2563eb`、`#dc2626`、`#16a34a`、`#9333ea` 等非品牌色
- 用 Tailwind 默认绿红表示多空
- 为单个 Tab 再做一套私有调色板
- 把多条对等曲线都画成海军蓝的深浅变化
- 用 `#FFF100` 画白底细线
- 把曾经的绿/金对照色重新映射成与主序列相同的 navy
