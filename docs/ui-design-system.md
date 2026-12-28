# CLSA_EQD UI 设计范式

改界面或做图前先读本文。颜色只从 [`utils/brand.ts`](../utils/brand.ts) 取。禁止在组件里新造 hex。

品牌依据：CLSA Brand Guidelines（Blue `#000066`、Yellow `#FFF100`、White）与 CITIC/CLSA Logo guideline（Red `#D20A10`、Ink `#1C1C1B`）。

## 颜色

| Token | Hex | 用途 |
|---|---|---|
| `BRAND.blue` | `#000066` | 顶栏、主按钮、标题、主序列、多头/盈利 |
| `BRAND.yellow` | `#FFF100` | 选中底、高亮点、Logo 黄。白底上不当细线主色 |
| `BRAND.citicRed` | `#D20A10` | 空头/亏损、风险数字、Put |
| `BRAND.ink` | `#1C1C1B` | 正文、轴标签 |
| `BRAND.white` | `#FFFFFF` | 卡片与图表面 |

旧色 `#EAB308`、`#E20000` 已废弃。多序列只用 `CHART_SERIES`（navy 明度阶梯 + citicRed + ink），不要引入绿、青、紫、橙。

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

1. 从 `utils/brand.ts` 导入 `BRAND`、`CHART_SERIES`、`CHART_GRID`、`CHART_TOOLTIP`、`COLORSCALE_*`。
2. 主序列 `BRAND.blue`。对照或拟合可用 navy 明度，不要用 `#FFF100` 画细线。
3. Call / 多：navy。Put / 空：citicRed。
4. 网格 `CHART_GRID`，轴与刻度 `CHART_AXIS`，tooltip `CHART_TOOLTIP`。
5. 三维面：`COLORSCALE_NAVY` 或 `COLORSCALE_HIGHLIGHT`。正负风险面：`COLORSCALE_DIVERGING`。
6. 必须给横轴变量名。轴标题、图例用 ink / muted。

Recharts 示例：

```tsx
import { BRAND, CHART_GRID, CHART_SERIES, CHART_TOOLTIP } from '../../utils/brand';

<CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID} />
<Line dataKey="nav" stroke={BRAND.blue} strokeWidth={2} dot={false} />
<Line dataKey="peer" stroke={CHART_SERIES[2]} strokeWidth={1.5} dot={false} />
<Tooltip contentStyle={CHART_TOOLTIP} />
```

Plotly 示例：

```tsx
import { BRAND, COLORSCALE_NAVY } from '../../utils/brand';

colorscale: COLORSCALE_NAVY
marker: { color: BRAND.citicRed }
highlightcolor: BRAND.yellow
```

## QIS

`components/dashboard/qisTheme.ts` 从 `BRAND` 导出。新图优先 `BRAND` / `CHART_SERIES`。`QIS.gold` 只用于高亮底，曲线用 `QIS.navy` 或 `CHART_SERIES`。

## 禁止

- 组件内写死 `#EAB308`、`#E20000`、`#2563eb`、`#dc2626`、`#16a34a`、`#9333ea` 等非品牌色
- 用 Tailwind 默认绿红表示多空
- 为单个 Tab 再做一套私有调色板
