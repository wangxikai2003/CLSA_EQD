# AGENTS.md — CLSA_EQD 并行开发协议

给所有 coding agent 与人。开工前读完本节。违反协议是功能丢失（Corr / Workbench / Regime2 曾因此从线上消失）的直接原因。

## 单一主干

- **`main` 是唯一可部署 tip**，也是唯一开工基线。
- Cloud Run 服务 `exotic-option-architect-peter-xikaiwang`（us-west1）只从 `main` 发布。`./deploy.sh` 会拒绝其它分支，除非协调者显式设置 `ALLOW_NON_MAIN_DEPLOY=1`。
- 禁止把长寿命 `cursor/*` 当成第二套主干。功能分支寿命应短于 3 天，每天 rebase `origin/main`。
- 算法实验放 `research/<topic>`，**默认不部署**。要上线必须 PR 进 `main`，并带回归测试。
- `research/correlation-phase1` 是研究树，不是运行时。运行时 Corr 只以 `main` 上的瘦身 `research/correlation/` + `data/corr_*` 为准。禁止用该分支整棵 checkout 覆盖本地 `main`。

## 开工

```bash
git fetch origin
git switch -c cursor/<task-id> origin/main
```

1. 在 PR 标题标明 lane：`[qis]` `[corr]` `[exotic]` `[market]` `[platform]`。
2. 只改本 lane 的路径。越界改动在 PR 正文写 **Cross-lane**，并由 platform 负责合并。
3. **禁止 `git stash` 跨分支搬功能。** 未完成的工作 push 到 `wip/<task-id>`。`./deploy.sh` 在 stash 非空时会拒绝部署（`ALLOW_STASH_DEPLOY=1` 可强行覆盖）。
4. 合并前本地必跑：`npm run build` 与 `PYTHONPATH=backend pytest backend/tests -q`。
5. 同时只允许一个部署执行者。其它 agent 只开 PR。部署后 `./deploy.sh` 会对新 revision 打 tag 做 smoke，失败则**不切流量**。
6. **部署前必须把仍活着的功能 tip 合进 `main`。** 只改 `App.tsx` / logo / 顶栏就从 `main` 发布，会把仍停在 `cursor/<task>`、尚未合入的 Event/QIS 等提交从线上挤掉。`./deploy.sh` 会扫描近 3 天有更新、且含应用源码差异的 `origin/cursor/*` tip；发现未合入则拒绝（`ALLOW_UNMERGED_REMOTES=1` 可强行覆盖）。

## 模块所有权

| Lane | 可写 | 需协调才能改 |
|---|---|---|
| qis | `backend/engine/*signal*.py`, `calendar_vol_strategy.py`, `components/dashboard/QisView.tsx`, `backend/tests/test_*signal*` / `test_calendar_vol*` | `App.tsx` 顶栏、`backend/app.py` 路由表 |
| corr | `backend/api/v1/correlation.py`, `realized_corr_service.py`, `*Corr*Panel.tsx`, `data/corr_*`, `services/api_v1/correlation.ts` | 其它 Market 子 tab |
| exotic | `components/ExoticWorkbench/**`, `backend/api/v1/exotic_workbench.py`, `vectorized_engine.py`, `services/api_v1/exotic.ts` | Legacy `ExoticPricer.tsx`（默认只读） |
| market | `YieldCurveView.tsx`, `VolAnalyticsView.tsx`, `RvIvPredictView.tsx`, `VolatilitySurface.tsx`, `StrikeAxis*`, `services/api_v1/market.ts`, `backend/engine/rv_iv_predict.py` | 非 market 的 API client |
| platform | `Dockerfile`, `deploy.sh`, `backend/app.py` 挂载, `.github/`, `backend/data_paths.py`, `services/api_v1/http.ts` | 业务公式 |

共享客户端已按域拆到 `services/api_v1/*.ts`，桶文件是 `services/api_v1/index.ts`。不要再把新接口拼进一个巨型 `api_v1.ts`。

冲突若落在 `services/api_v1/index.ts`、`App.tsx`、`Dockerfile`、`backend/app.py`：禁止机械取一侧，由 platform lane 合并。

## UI 与做图

- 改界面、按钮、表格或任何图表前，先读 [docs/ui-design-system.md](docs/ui-design-system.md)。
- 颜色只从 [`utils/brand.ts`](utils/brand.ts) 取：`BRAND`、`SEMANTIC`、`CHART_SERIES`、`seriesColor`、`seriesDash`、`COLORSCALE_*`。禁止新造 hex，禁止使用已废弃的 `#EAB308`、`#E20000` 和 Tailwind 彩虹色。
- 主序列 navy `#000066`，空头/亏损 citicRed `#D20A10`。品牌黄可以做图：填充和标记用 `#FFF100`，白底细线用 `BRAND.yellowStroke`。同一张图的对等曲线必须色相不同，禁止只用 navy 明度阶梯区分。序列超出色板时用 `seriesDash`。英文 Lato，中文 Noto Sans SC。
- QIS 继续用 `qisTheme.ts`，但其色值必须来自 `BRAND`。`QIS.green` 是黄线，不能再等于主序列 navy。

## 信号 / Regime 变更

- 新 `signal_mode` 必须带确定性单元测试，并在 `QisView` 文案里说明语义。
- 改变已有仓位含义的开关（例如 stress force-flat）先做 A/B，结果放 `data/exports/sweeps/`（该目录默认不入库），报告进 PR。默认保持「只挡住新开仓」。
- Dockerfile 只预热 quantile cache。garch / regime / regime2 首次请求可能冷启动，UI 需保持可等待，不要在镜像构建里跑全量 garch。

## 数据与密钥

- `data/cffex_vol.sqlite` **不在 git**。从上级仓库 `vol_trading` 同步，见 README「数据」。没有该文件无法 `./deploy.sh`。
- Wind 账号只用环境变量 `WIND_USER` / `WIND_PASSWORD` / `WIND_DSN`。禁止写入仓库。
- 不要提交 `data/synth_tenors_cache.json.gz` 或 `data/exports/` 扫描结果。

## 部署

```bash
git switch main && git pull
./deploy.sh          # 新 revision 0% 流量 → smoke → 才切 100%
```

Smoke 探针：`/api/v1/correlation/universe`、`/api/v1/market/yield-curve`、`/api/v1/exotic/presets`、`/api/v1/qis/strategies`，以及 `equity_3_6_calendar_vol_300?signal_mode=regime2`。
