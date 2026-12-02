import React, { useEffect, useMemo, useState } from 'react';
import {
  ResponsiveContainer,
  ScatterChart,
  Scatter,
  XAxis,
  YAxis,
  ZAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  LineChart,
  Line,
  BarChart,
  Bar,
  ReferenceLine,
  Cell,
} from 'recharts';
import { CalendarClock, ExternalLink, Info } from 'lucide-react';

const PAYLOAD_URL = '/event-driven/dashboard_payload.json';
const HTML_URL = '/event-driven/earnings_vrp_dashboard.html';

type WlsFilter = 'ALL' | 'OK' | 'FAIL';

interface PanelRow {
  ticker: string;
  ead_date: string;
  ead_timing?: string;
  t0?: string;
  t1?: string;
  wls_status?: string;
  implied_move?: number | null;
  realized_c2c?: number | null;
  realized_idio?: number | null;
  spread_c2c?: number | null;
  surprise_ratio?: number | null;
  std_move?: number | null;
  clean_vol?: number | null;
  alpha?: number | null;
  beta?: number | null;
  beta_tstat?: number | null;
  r_squared?: number | null;
  num_expiries?: number | null;
  calendar_source?: string;
  timing_inferred?: boolean;
}

interface TickerSummary {
  ticker: string;
  n_events: number;
  n_ok: number;
  mean_implied?: number | null;
  mean_realized_c2c?: number | null;
  mean_spread_c2c?: number | null;
  win_rate?: number | null;
  mean_clean_vol?: number | null;
  mean_r2?: number | null;
  std_std_move?: number | null;
}

interface Payload {
  generated_at?: string;
  universe_note?: string;
  n_tickers?: number;
  n_events?: number;
  report?: {
    full_sample?: Record<string, number | null | undefined>;
    quintile_note?: string;
  };
  ticker_summary: TickerSummary[];
  panel: PanelRow[];
  algorithms?: Record<string, string>;
}

const NAVY = '#000066';
const GOLD = '#EAB308';
const MUTED = '#94a3b8';

/** UI 字段 / 公式辞典（与 research/earnings_term_structure 实现一致） */
const GLOSSARY: { group: string; rows: { term: string; formula: string }[] }[] = [
  {
    group: '状态与筛选',
    rows: [
      {
        term: 'OK / OK only',
        formula:
          'WLS 期限结构拟合成功。OK = ≥3 个到期日的加权最小二乘；OK_TWO_POINT = 恰好 2 个到期日且都含财报（闭式解）。筛选「OK only」包含二者及带诊断后缀的成功拟合（如 OK+NEGATIVE_ALPHA）。Fail = 拟合失败（INSUFFICIENT_EXPIRIES / FIT_FAILED / NO_OPTIONS_ON_T0 等）。',
      },
      {
        term: 'N (OK) / n_ok',
        formula: '当前筛选下 wls_status 以 OK 开头的事件数。',
      },
      {
        term: 'Win Rate',
        formula: 'P(spread_c2c > 0) = P(implied_move > realized_c2c)，即隐含财报波幅大于实现波幅的比例。',
      },
    ],
  },
  {
    group: '时间对齐（BMO / AMC）',
    rows: [
      {
        term: 'EAD',
        formula: 'Earnings announcement date（财报日，日历日）。',
      },
      {
        term: 'Timing',
        formula: 'BMO = before market open；AMC = after market close；UNKNOWN 由启发式推断。',
      },
      {
        term: 't0 / t1',
        formula:
          'Close-to-close 两端交易日。AMC：t0 = EAD，t1 = 下一交易日；BMO：t0 = EAD 前一交易日，t1 = EAD。实现收益用这两日的 adj_close。',
      },
    ],
  },
  {
    group: 'Implied（事前剥离）',
    rows: [
      {
        term: 'WLS 模型',
        formula:
          'σ²_ATM(T) = α + β · (D / T_eff)。对多个到期日做加权最小二乘；权重来自 ATM 点流动性/离散度。',
      },
      {
        term: 'D',
        formula:
          '到期日收盘是否仍覆盖财报时刻：覆盖则 D=1，否则 D=0。BMO 时间戳 09:30 ET，AMC 16:00 ET。',
      },
      {
        term: 'T_eff',
        formula:
          '有效方差时间（年）：按 NYSE session / overnight / weekend 权重累加后 ÷ 344.55（Dubinsky 惯例）。',
      },
      {
        term: 'Implied / implied_move',
        formula: '√max(β, 0)。财报跳跃的隐含波幅（小数，UI 显示为 %）。β≤0 时记 0。',
      },
      {
        term: 'α / Alpha',
        formula: 'WLS 截距 = 非财报「干净」方差水平（日方差量纲，经 T_eff 归一后的回归截距）。',
      },
      {
        term: 'β / Beta（strip）',
        formula: 'WLS 斜率 = 财报跳跃方差贡献；implied_move = √max(β,0)。注意：不同于股票对 SPY 的 β_SPY。',
      },
      {
        term: 'β-t / beta_tstat',
        formula: '斜率 β 的 t 统计量（WLS）。',
      },
      {
        term: 'R²',
        formula: 'WLS 拟合优度。',
      },
      {
        term: 'Nexp / num_expiries',
        formula: '进入回归的到期日个数（有效 ATM 方差点数量）。',
      },
      {
        term: 'clean_vol',
        formula: '√max(α, 0)，非财报「干净」波动率水平（年化口径与 α 定义一致）。',
      },
    ],
  },
  {
    group: 'Realized（事后实现）—— UI 里的 RV 即 Realized C2C',
    rows: [
      {
        term: 'RV / Realized C2C / realized_c2c',
        formula:
          'r = ln(adj_close_t1 / adj_close_t0)；realized_c2c = |r|。即财报窗口收盘到收盘的绝对对数收益。RV 在本页是 Realized Volatility/Move 的简称，不是 21 日历史波动率。',
      },
      {
        term: 'signed_return',
        formula: 'r = ln(adj_close_t1 / adj_close_t0)（有符号）。',
      },
      {
        term: 'realized_idio',
        formula:
          '|r − β_SPY · r_SPY|；β_SPY 为截止 t0 的 60 个交易日对 SPY 的 OLS 斜率；r_SPY 为同一 [t0,t1] 窗口。',
      },
      {
        term: 'β_SPY',
        formula: 'Cov(r_i, r_SPY) / Var(r_SPY)，60 日滚动，止于 t0。',
      },
    ],
  },
  {
    group: '价差与标准化',
    rows: [
      {
        term: 'Spread / spread_c2c',
        formula: 'implied_move − realized_c2c。>0 表示隐含高于实现（卖方有利 / VRP 为正）。',
      },
      {
        term: 'Surprise / surprise_ratio',
        formula: 'realized_c2c / implied_move。=1 刚好打满隐含；>1 实现超过隐含。',
      },
      {
        term: 'std_move',
        formula:
          'signed_return / √(implied_move² + max(α,0)/252)。Dubinsky 风格标准化收益；全样本 σ(std_move)<1 与正 spread 一致。',
      },
      {
        term: 'σ(std_move)',
        formula: '当前筛选事件上 std_move 的样本标准差（ddof=1）。',
      },
    ],
  },
  {
    group: '历史对照（面板字段，表中可选）',
    rows: [
      {
        term: 'hist_realized_c2c_mean / median',
        formula: '同 ticker 在本次事件之前、最多 8 次历史 realized_c2c 的均值/中位数（至少 4 次才计）。',
      },
      {
        term: 'iv_to_hist_rv_ratio',
        formula: 'implied_move / hist_realized_c2c_mean。',
      },
      {
        term: 'implied_move_pct_rank',
        formula: '本次 implied_move 在历史 realized_c2c 样本中的经验分位（≤ 的比例）。',
      },
    ],
  },
];

const isOkStatus = (s?: string | null) => !!s && (s === 'OK' || s.startsWith('OK'));

const pct = (x: number | null | undefined, d = 2) =>
  x == null || !Number.isFinite(x) ? '—' : `${(100 * x).toFixed(d)}%`;
const num = (x: number | null | undefined, d = 3) =>
  x == null || !Number.isFinite(x) ? '—' : Number(x).toFixed(d);

const mean = (xs: number[]) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : NaN);
const stdev = (xs: number[]) => {
  if (xs.length < 2) return NaN;
  const m = mean(xs);
  return Math.sqrt(xs.reduce((s, x) => s + (x - m) ** 2, 0) / (xs.length - 1));
};

const Kpi: React.FC<{ label: string; value: string; hint?: string }> = ({ label, value, hint }) => (
  <div className="bg-white border border-slate-200 rounded-lg px-3 py-2.5 min-w-[110px]">
    <div className="text-[10px] uppercase tracking-wide text-slate-500 font-bold">{label}</div>
    <div className="text-xl font-bold tabular-nums text-[#000066]">{value}</div>
    {hint ? <div className="text-[10px] text-slate-400 mt-0.5">{hint}</div> : null}
  </div>
);

const ChartCard: React.FC<{ title: string; children: React.ReactNode; note?: string }> = ({
  title,
  children,
  note,
}) => (
  <div className="bg-white border border-slate-200 rounded-lg p-3 shadow-sm">
    <div className="flex items-center justify-between mb-2 gap-2">
      <div className="text-xs font-bold text-[#000066]">{title}</div>
      {note ? <div className="text-[10px] text-slate-400 font-mono">{note}</div> : null}
    </div>
    <div className="h-[280px]">{children}</div>
  </div>
);

const EventDrivenStudyView: React.FC = () => {
  const [payload, setPayload] = useState<Payload | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [ticker, setTicker] = useState<string>('ALL');
  const [status, setStatus] = useState<WlsFilter>('OK');
  const [showAlgo, setShowAlgo] = useState(true);

  useEffect(() => {
    const ac = new AbortController();
    setLoading(true);
    setErr(null);
    fetch(PAYLOAD_URL, { signal: ac.signal })
      .then(async (r) => {
        if (!r.ok) throw new Error(`payload HTTP ${r.status}`);
        return r.json() as Promise<Payload>;
      })
      .then((d) => {
        if (!ac.signal.aborted) setPayload(d);
      })
      .catch((e) => {
        if ((e as Error)?.name === 'AbortError' || ac.signal.aborted) return;
        setErr(String(e));
        setPayload(null);
      })
      .finally(() => {
        if (!ac.signal.aborted) setLoading(false);
      });
    return () => ac.abort();
  }, []);

  const tickers = useMemo(() => {
    if (!payload) return [] as string[];
    return [...new Set(payload.panel.map((r) => r.ticker))].sort();
  }, [payload]);

  const filtered = useMemo(() => {
    if (!payload) return [] as PanelRow[];
    return payload.panel.filter((r) => {
      if (ticker !== 'ALL' && r.ticker !== ticker) return false;
      const ok = isOkStatus(r.wls_status);
      if (status === 'OK' && !ok) return false;
      if (status === 'FAIL' && ok) return false;
      return true;
    });
  }, [payload, ticker, status]);

  const okRows = useMemo(
    () =>
      filtered.filter(
        (r) => isOkStatus(r.wls_status) && r.implied_move != null && r.realized_c2c != null
      ),
    [filtered]
  );

  const kpis = useMemo(() => {
    const imp = okRows.map((r) => r.implied_move as number);
    const rv = okRows.map((r) => r.realized_c2c as number);
    const sp = okRows.map((r) => r.spread_c2c as number);
    const sm = okRows.map((r) => r.std_move as number).filter((x) => Number.isFinite(x));
    return {
      n: okRows.length,
      meanImp: mean(imp),
      meanRv: mean(rv),
      meanSp: mean(sp),
      win: sp.length ? sp.filter((x) => x > 0).length / sp.length : NaN,
      sigmaSm: stdev(sm),
    };
  }, [okRows]);

  const scatterData = useMemo(
    () =>
      okRows.map((r) => ({
        x: 100 * (r.implied_move as number),
        y: 100 * (r.realized_c2c as number),
        ticker: r.ticker,
        ead: r.ead_date,
        spread: r.spread_c2c,
      })),
    [okRows]
  );

  const tsData = useMemo(() => {
    const rows = [...okRows].sort((a, b) => String(a.ead_date).localeCompare(String(b.ead_date)));
    return rows.map((r) => ({
      d: String(r.ead_date).slice(0, 10),
      spread: 100 * (r.spread_c2c as number),
      ticker: r.ticker,
    }));
  }, [okRows]);

  const histData = useMemo(() => {
    const vals = okRows.map((r) => r.surprise_ratio as number).filter((x) => Number.isFinite(x));
    if (!vals.length) return [] as { bin: string; n: number }[];
    const lo = Math.min(...vals);
    const hi = Math.max(...vals);
    const bins = 12;
    const width = (hi - lo) / bins || 1;
    const counts = Array.from({ length: bins }, () => 0);
    vals.forEach((v) => {
      let i = Math.floor((v - lo) / width);
      if (i >= bins) i = bins - 1;
      if (i < 0) i = 0;
      counts[i] += 1;
    });
    return counts.map((n, i) => ({
      bin: (lo + (i + 0.5) * width).toFixed(2),
      n,
    }));
  }, [okRows]);

  const yearlyData = useMemo(() => {
    const by: Record<string, PanelRow[]> = {};
    okRows.forEach((r) => {
      const y = String(r.ead_date).slice(0, 4);
      if (!y) return;
      (by[y] ||= []).push(r);
    });
    return Object.keys(by)
      .sort()
      .map((y) => {
        const rows = by[y];
        const sp = rows.map((r) => r.spread_c2c as number);
        const imp = rows.map((r) => r.implied_move as number);
        const rv = rows.map((r) => r.realized_c2c as number);
        return {
          year: y,
          n: rows.length,
          mean_implied: mean(imp),
          mean_realized: mean(rv),
          mean_spread: mean(sp),
          win_rate: sp.filter((x) => x > 0).length / sp.length,
          mean_spread_pct: 100 * mean(sp),
        };
      });
  }, [okRows]);

  const barData = useMemo(() => {
    if (ticker !== 'ALL') {
      return [...okRows]
        .sort((a, b) => String(a.ead_date).localeCompare(String(b.ead_date)))
        .map((r) => ({
          label: String(r.ead_date).slice(5, 10),
          beta: r.beta,
          r2: r.r_squared,
        }));
    }
    const by: Record<string, number[]> = {};
    okRows.forEach((r) => {
      (by[r.ticker] ||= []).push(r.spread_c2c as number);
    });
    return Object.keys(by)
      .sort()
      .map((t) => ({
        label: t,
        spread: 100 * mean(by[t]),
      }));
  }, [okRows, ticker]);

  const summaryRows = useMemo(() => {
    if (!payload) return [] as TickerSummary[];
    if (ticker === 'ALL') return payload.ticker_summary;
    return payload.ticker_summary.filter((r) => r.ticker === ticker);
  }, [payload, ticker]);

  const reset = () => {
    setTicker('ALL');
    setStatus('OK');
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-[#000066] flex items-center gap-2">
            <CalendarClock size={18} className="text-[#EAB308]" />
            Event Driven Study
          </h2>
          <p className="text-[11px] text-slate-500 max-w-3xl mt-1">
            Earnings VRP · Multi-expiry WLS strip（Dubinsky）· NDX 成分期权 · Implied vs Realized C2C ·
            事件级 EAD / αβ / R² · 历年面板
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setShowAlgo((v) => !v)}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 text-[11px] font-bold rounded-md border border-slate-200 ${
              showAlgo ? 'bg-[#000066] text-white' : 'bg-white text-[#000066] hover:bg-slate-50'
            }`}
          >
            <Info size={12} />
            算法口径
          </button>
          <a
            href={HTML_URL}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 text-[11px] font-bold text-[#000066] border border-slate-200 bg-white px-3 py-1.5 rounded-md hover:bg-slate-50"
          >
            <ExternalLink size={12} />
            静态页
          </a>
        </div>
      </div>

      {showAlgo && (
        <div className="bg-slate-50 border border-slate-200 rounded-lg p-3 space-y-3 max-h-[420px] overflow-auto">
          <div className="text-[10px] font-bold uppercase tracking-wide text-[#000066]">
            字段与公式辞典（与引擎一致）
          </div>
          {GLOSSARY.map((g) => (
            <div key={g.group} className="space-y-1.5">
              <div className="text-[11px] font-bold text-[#000066] border-b border-slate-200 pb-1">{g.group}</div>
              {g.rows.map((row) => (
                <div key={row.term} className="text-[11px] text-slate-600 grid grid-cols-1 md:grid-cols-12 gap-1">
                  <div className="md:col-span-3 font-mono font-bold text-[#000066]">{row.term}</div>
                  <div className="md:col-span-9 leading-relaxed">{row.formula}</div>
                </div>
              ))}
            </div>
          ))}
        </div>
      )}

      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-wrap gap-2 items-center">
          <label className="text-[10px] font-bold uppercase tracking-wide text-slate-500">
            Ticker
            <select
              value={ticker}
              onChange={(e) => setTicker(e.target.value)}
              className="mt-1 block px-2 py-1.5 text-xs font-bold border border-slate-200 rounded-md bg-slate-50 text-[#000066] min-w-[120px]"
            >
              <option value="ALL">全部（截面）</option>
              {tickers.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
          </label>
          <div className="flex gap-1 bg-slate-100 p-1 rounded-lg">
            {([
              ['ALL', 'All WLS'],
              ['OK', 'OK only'],
              ['FAIL', 'Fail'],
            ] as const).map(([id, label]) => (
              <button
                key={id}
                type="button"
                onClick={() => setStatus(id)}
                className={`px-2.5 py-1 text-[11px] font-bold rounded-md ${
                  status === id ? 'bg-white text-[#000066] shadow' : 'text-slate-500'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={reset}
            className="px-2.5 py-1.5 text-[11px] font-bold rounded-md border border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
          >
            重置
          </button>
        </div>
        <div className="text-[10px] text-slate-400 font-mono">
          {payload?.n_tickers ?? '—'} tickers · {payload?.n_events ?? '—'} events · gen{' '}
          {payload?.generated_at?.slice(0, 19) ?? '—'}
        </div>
      </div>

      {loading && (
        <div className="text-xs text-slate-400 py-10 text-center flex items-center justify-center gap-2">
          <span className="inline-block h-2 w-2 rounded-full bg-[#EAB308] animate-pulse" />
          Loading Earnings VRP panel…
        </div>
      )}
      {err && (
        <div className="text-xs text-rose-600 bg-rose-50 border border-rose-100 rounded-lg px-3 py-2">{err}</div>
      )}

      {!loading && payload && (
        <>
          <div className="flex flex-wrap gap-2">
            <Kpi label="N (OK)" value={String(kpis.n)} hint="WLS 成功事件" />
            <Kpi label="Mean Implied" value={pct(kpis.meanImp)} hint="√max(β,0)" />
            <Kpi label="Mean Realized C2C" value={pct(kpis.meanRv)} hint="|ln S_t1/S_t0|" />
            <Kpi label="Mean Spread" value={pct(kpis.meanSp)} hint="imp − realized" />
            <Kpi label="Win Rate" value={pct(kpis.win, 1)} hint="spread &gt; 0" />
            <Kpi label="σ(std_move)" value={num(kpis.sigmaSm, 2)} hint="&lt;1 ⇒ rich" />
          </div>

          <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
            <ChartCard title="Implied vs Realized C2C (%)" note="RV = |r| C2C">
              <ResponsiveContainer width="100%" height="100%">
                <ScatterChart margin={{ top: 8, right: 12, left: 0, bottom: 4 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis
                    type="number"
                    dataKey="x"
                    name="Implied"
                    tick={{ fontSize: 10 }}
                    unit="%"
                    label={{ value: 'Implied %', position: 'insideBottom', offset: -2, fontSize: 10 }}
                  />
                  <YAxis
                    type="number"
                    dataKey="y"
                    name="Realized"
                    tick={{ fontSize: 10 }}
                    unit="%"
                    width={40}
                    label={{ value: 'RV %', angle: -90, position: 'insideLeft', fontSize: 10 }}
                  />
                  <ZAxis range={[40, 40]} />
                  <Tooltip
                    cursor={{ strokeDasharray: '3 3' }}
                    contentStyle={{ fontSize: 11 }}
                    formatter={(v: number) => (v == null ? '—' : Number(v).toFixed(2))}
                    labelFormatter={(_, payload) => {
                      const p = payload?.[0]?.payload;
                      return p ? `${p.ticker} · ${p.ead}` : '';
                    }}
                  />
                  <Scatter
                    name="45°"
                    data={[{ x: 0, y: 0 }, { x: 40, y: 40 }]}
                    line={{ stroke: MUTED, strokeDasharray: '4 4' }}
                    shape={() => null}
                    legendType="line"
                  />
                  <Scatter name="Events" data={scatterData} fill={NAVY} fillOpacity={0.75} />
                </ScatterChart>
              </ResponsiveContainer>
            </ChartCard>

            <ChartCard title="Spread (imp − rv) over time" note="%">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={tsData} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="d" tick={{ fontSize: 10 }} minTickGap={28} />
                  <YAxis tick={{ fontSize: 10 }} width={40} />
                  <Tooltip contentStyle={{ fontSize: 11 }} />
                  <ReferenceLine y={0} stroke={MUTED} />
                  <Line
                    type="monotone"
                    dataKey="spread"
                    name="Spread %"
                    stroke={GOLD}
                    strokeWidth={1.8}
                    dot={{ r: 2.5, fill: NAVY }}
                    connectNulls
                  />
                </LineChart>
              </ResponsiveContainer>
            </ChartCard>

            <ChartCard title="Surprise ratio distribution" note="rv / implied">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={histData} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="bin" tick={{ fontSize: 9 }} interval={1} />
                  <YAxis allowDecimals={false} tick={{ fontSize: 10 }} width={32} />
                  <Tooltip contentStyle={{ fontSize: 11 }} />
                  <Bar dataKey="n" name="Count" fill={NAVY} radius={[3, 3, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>

            <ChartCard
              title={ticker === 'ALL' ? 'Mean spread by ticker (%)' : 'Event β / R²'}
              note={ticker === 'ALL' ? 'OK events' : ticker}
            >
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={barData} margin={{ top: 8, right: 12, left: 0, bottom: 24 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="label" tick={{ fontSize: 9 }} interval={0} angle={-35} textAnchor="end" height={50} />
                  <YAxis tick={{ fontSize: 10 }} width={40} />
                  <Tooltip contentStyle={{ fontSize: 11 }} />
                  <Legend wrapperStyle={{ fontSize: 11 }} />
                  {ticker === 'ALL' ? (
                    <Bar dataKey="spread" name="Mean spread %" radius={[3, 3, 0, 0]}>
                      {barData.map((row, i) => (
                        <Cell
                          key={i}
                          fill={(row as { spread?: number }).spread != null && (row as { spread?: number }).spread! >= 0 ? NAVY : '#e11d48'}
                        />
                      ))}
                    </Bar>
                  ) : (
                    <>
                      <Bar dataKey="beta" name="β" fill={NAVY} radius={[3, 3, 0, 0]} />
                      <Bar dataKey="r2" name="R²" fill={GOLD} radius={[3, 3, 0, 0]} />
                    </>
                  )}
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>
          </div>

          <div className="bg-white border border-slate-200 rounded-lg p-3 shadow-sm space-y-2">
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-bold text-[#000066]">历年面板（有数据以来）</h3>
              <span className="text-[10px] text-slate-400">year · N · mean imp/rv/spread · win</span>
            </div>
            <div className="h-[220px]">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={yearlyData} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="year" tick={{ fontSize: 11 }} />
                  <YAxis tick={{ fontSize: 10 }} width={40} unit="%" />
                  <Tooltip
                    contentStyle={{ fontSize: 11 }}
                    formatter={(v: number, name: string) =>
                      name.includes('rate') ? pct(v) : `${Number(v).toFixed(2)}%`
                    }
                  />
                  <Legend wrapperStyle={{ fontSize: 11 }} />
                  <Bar dataKey="mean_spread_pct" name="Mean spread %" fill={NAVY} radius={[3, 3, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
            <div className="overflow-auto border border-slate-100 rounded-md">
              <table className="w-full text-[11px] whitespace-nowrap">
                <thead className="bg-slate-50 sticky top-0">
                  <tr className="text-left text-slate-500">
                    {['Year', 'N', 'Mean Implied', 'Mean Realized C2C', 'Mean Spread', 'Win'].map((h) => (
                      <th key={h} className="px-2 py-1.5 font-bold">
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {yearlyData.map((r) => (
                    <tr key={r.year} className="border-t border-slate-100">
                      <td className="px-2 py-1.5 font-bold text-[#000066]">{r.year}</td>
                      <td className="px-2 py-1.5 tabular-nums">{r.n}</td>
                      <td className="px-2 py-1.5 tabular-nums">{pct(r.mean_implied)}</td>
                      <td className="px-2 py-1.5 tabular-nums">{pct(r.mean_realized)}</td>
                      <td className="px-2 py-1.5 tabular-nums font-bold text-[#000066]">{pct(r.mean_spread)}</td>
                      <td className="px-2 py-1.5 tabular-nums">{pct(r.win_rate, 1)}</td>
                    </tr>
                  ))}
                  {!yearlyData.length && (
                    <tr>
                      <td colSpan={6} className="px-2 py-4 text-center text-slate-400">
                        无 OK 事件
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>

          <div className="bg-white border border-slate-200 rounded-lg p-3 shadow-sm space-y-2">
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-bold text-[#000066]">事件面板（EAD · 建模参数）</h3>
              <span className="text-[10px] text-slate-400">{filtered.length} rows</span>
            </div>
            <div className="overflow-auto max-h-[380px] border border-slate-100 rounded-md">
              <table className="w-full min-w-[1100px] text-[11px] whitespace-nowrap">
                <thead className="bg-slate-50 sticky top-0 z-10">
                  <tr className="text-right text-slate-500">
                    {[
                      ['Ticker', 'left'],
                      ['EAD', 'left'],
                      ['Timing', 'left'],
                      ['t0', 'left'],
                      ['t1', 'left'],
                      ['Implied', ''],
                      ['Realized C2C', ''],
                      ['Spread', ''],
                      ['α', ''],
                      ['β', ''],
                      ['β-t', ''],
                      ['R²', ''],
                      ['N_exp', ''],
                      ['Status', 'left'],
                    ].map(([h, align]) => (
                      <th
                        key={h}
                        className={`px-2 py-1.5 font-bold ${align === 'left' ? 'text-left' : ''}`}
                      >
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {[...filtered]
                    .sort((a, b) => String(b.ead_date).localeCompare(String(a.ead_date)))
                    .map((r, i) => (
                      <tr key={`${r.ticker}-${r.ead_date}-${i}`} className="border-t border-slate-100 hover:bg-slate-50">
                        <td className="px-2 py-1.5 text-left font-bold text-[#000066]">{r.ticker}</td>
                        <td className="px-2 py-1.5 text-left font-mono">{r.ead_date}</td>
                        <td className="px-2 py-1.5 text-left">{r.ead_timing ?? '—'}</td>
                        <td className="px-2 py-1.5 text-left font-mono text-slate-500">{r.t0 ?? '—'}</td>
                        <td className="px-2 py-1.5 text-left font-mono text-slate-500">{r.t1 ?? '—'}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums">{pct(r.implied_move)}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums">{pct(r.realized_c2c)}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums font-bold">{pct(r.spread_c2c)}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums">{num(r.alpha, 4)}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums">{num(r.beta, 4)}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums">{num(r.beta_tstat, 2)}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums">{num(r.r_squared, 3)}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums">{r.num_expiries ?? '—'}</td>
                        <td className="px-2 py-1.5 text-left">
                          <span
                            className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${
                              isOkStatus(r.wls_status)
                                ? 'bg-emerald-50 text-emerald-700'
                                : 'bg-rose-50 text-rose-700'
                            }`}
                          >
                            {r.wls_status ?? '—'}
                          </span>
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="bg-white border border-slate-200 rounded-lg p-3 shadow-sm space-y-2">
            <h3 className="text-xs font-bold text-[#000066]">标的汇总</h3>
            <div className="overflow-auto max-h-[280px] border border-slate-100 rounded-md">
              <table className="w-full text-[11px] whitespace-nowrap">
                <thead className="bg-slate-50 sticky top-0">
                  <tr className="text-right text-slate-500">
                    {['Ticker', 'N', 'OK', 'Mean Implied', 'Mean Realized C2C', 'Mean Spread', 'Win', 'Mean R²', 'σ(std)'].map(
                      (h, i) => (
                        <th key={h} className={`px-2 py-1.5 font-bold ${i === 0 ? 'text-left' : ''}`}>
                          {h}
                        </th>
                      )
                    )}
                  </tr>
                </thead>
                <tbody>
                  {summaryRows.map((r) => (
                    <tr
                      key={r.ticker}
                      className="border-t border-slate-100 hover:bg-slate-50 cursor-pointer"
                      onClick={() => setTicker(r.ticker)}
                    >
                      <td className="px-2 py-1.5 text-left font-bold text-[#000066]">{r.ticker}</td>
                      <td className="px-2 py-1.5 text-right tabular-nums">{r.n_events}</td>
                      <td className="px-2 py-1.5 text-right tabular-nums">{r.n_ok}</td>
                      <td className="px-2 py-1.5 text-right tabular-nums">{pct(r.mean_implied)}</td>
                      <td className="px-2 py-1.5 text-right tabular-nums">{pct(r.mean_realized_c2c)}</td>
                      <td className="px-2 py-1.5 text-right tabular-nums font-bold">{pct(r.mean_spread_c2c)}</td>
                      <td className="px-2 py-1.5 text-right tabular-nums">{pct(r.win_rate, 1)}</td>
                      <td className="px-2 py-1.5 text-right tabular-nums">{num(r.mean_r2, 3)}</td>
                      <td className="px-2 py-1.5 text-right tabular-nums">{num(r.std_std_move, 2)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <p className="text-[10px] text-slate-400 leading-relaxed">
            {payload.universe_note} · full-sample mean imp {pct(payload.report?.full_sample?.mean_implied as number)} ·
            rv {pct(payload.report?.full_sample?.mean_realized_c2c as number)} · spread{' '}
            {pct(payload.report?.full_sample?.mean_spread_c2c as number)} · win{' '}
            {pct(payload.report?.full_sample?.win_rate as number, 1)}
          </p>
        </>
      )}
    </div>
  );
};

export default EventDrivenStudyView;
