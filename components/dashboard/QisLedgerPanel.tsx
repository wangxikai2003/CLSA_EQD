import React, { useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import { Download } from 'lucide-react';
import {
  fetchQisLedger,
  QisBlotterRow,
  QisHomParams,
  QisLedgerResponse,
  QisLedgerRow,
  QisVolRvParams,
} from '../../services/api_v1';
import { LedgerFormulaPanel, LedgerGreeksCharts } from './QisLedgerGreeksViz';

const ROLES = [
  { id: 'all', label: '全部' },
  { id: 'SHORT_LEG', label: 'Short Leg' },
  { id: 'LONG_LEG', label: 'Long Leg' },
  { id: 'HEDGE_FUT', label: 'Hedge Fut' },
  { id: 'LONG_SKEW', label: 'Long Skew' },
  { id: 'SHORT_KURT', label: 'Short Kurt' },
  { id: 'KURT_CORR', label: 'Kurt/Corr' },
  { id: 'SHORT_KURT_FRONT', label: 'Kurt Front' },
  { id: 'LONG_KURT_DEF', label: 'Kurt Deferred' },
] as const;

function money(v: number | null | undefined) {
  if (v == null || !Number.isFinite(v)) return '—';
  const abs = Math.abs(v);
  const body = abs >= 1e6 ? `${(v / 1e6).toFixed(2)}m` : abs >= 1e4 ? `${(v / 1e4).toFixed(1)}万` : v.toFixed(0);
  return body;
}

function num(v: number | null | undefined, digits = 2) {
  if (v == null || !Number.isFinite(v)) return '—';
  return v.toFixed(digits);
}

function pnlClass(v: number | null | undefined) {
  if (v == null || !Number.isFinite(v) || Math.abs(v) < 1e-8) return 'text-slate-500';
  return v > 0 ? 'text-[#000066]' : 'text-[#D20A10]';
}

function badges(actions: string[]) {
  const out: string[] = [];
  if (actions.includes('EXPIRY_SETTLE')) out.push('EXPIRY');
  if (actions.includes('CLOSE_ROLL') || actions.includes('FUTURES_ROLL')) out.push('ROLL');
  if (actions.includes('OPEN_NEW_VINTAGE')) out.push('NEW');
  return out;
}

function csvEscape(v: unknown) {
  const s = v == null ? '' : String(v);
  if (/[",\n]/.test(s)) return `"${s.replace(/"/g, '""')}"`;
  return s;
}

function downloadCsv(name: string, rows: QisLedgerRow[]) {
  const cols = [
    'ticker', 'leg_role', 'prev_pos', 'prev_close', 'trade_qty', 'avg_trade_price',
    'curr_pos', 'close_price', 'holding_pnl', 'trading_pnl', 'total_pnl',
    'eod_hedge_pt_delta', 'eod_delta', 'eod_gamma', 'eod_vega', 'eod_theta',
  ];
  const lines = [cols.join(',')].concat(
    rows.map((r) => cols.map((c) => csvEscape((r as unknown as Record<string, unknown>)[c])).join(',')),
  );
  const blob = new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

function LedgerTable({
  rows,
  blotter,
  expanded,
  onToggle,
  onOpen,
  aggregate,
  hideGreeks = false,
}: {
  rows: QisLedgerRow[];
  blotter: QisBlotterRow[];
  expanded: string | null;
  onToggle: (ticker: string) => void;
  onOpen: (ticker: string) => void;
  aggregate: boolean;
  hideGreeks?: boolean;
}) {
  const byTicker = useMemo(() => {
    const m = new Map<string, QisBlotterRow[]>();
    for (const b of blotter) {
      const list = m.get(b.ticker) || [];
      list.push(b);
      m.set(b.ticker, list);
    }
    return m;
  }, [blotter]);

  return (
    <table className="w-full min-w-[1080px] whitespace-nowrap text-[11px]">
      <thead className="sticky top-0 z-10 bg-white">
        <tr className="text-left text-slate-500 border-b border-slate-200">
          <th className="py-1.5 pr-2 font-bold">合约</th>
          <th className="py-1.5 pr-2 font-bold">角色</th>
          {!aggregate && <th className="py-1.5 pr-2 font-bold text-right">昨仓</th>}
          {!aggregate && <th className="py-1.5 pr-2 font-bold text-right">昨收</th>}
          <th className="py-1.5 pr-2 font-bold text-right">{aggregate ? '有交易天数' : '今日成交'}</th>
          {!aggregate && <th className="py-1.5 pr-2 font-bold text-right">成交均价</th>}
          <th className="py-1.5 pr-2 font-bold text-right">{aggregate ? '期末仓' : '今仓'}</th>
          <th className="py-1.5 pr-2 font-bold text-right">收盘价</th>
          <th className="py-1.5 pr-2 font-bold text-right">持有盈亏</th>
          <th className="py-1.5 pr-2 font-bold text-right">交易盈亏</th>
          <th className="py-1.5 pr-2 font-bold text-right">总盈亏</th>
          {!aggregate && !hideGreeks && (
            <th
              className="py-1.5 font-bold text-right"
              title="Dollar Δ=δ·m·F（当日同到期 F，不÷100）；Γ_c=γ·m·F²·0.01；ν=IV+1vol；Θ=1日"
            >
              Dollar Δ / Γ_c / ν / Θ
            </th>
          )}
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => {
          const fills = byTicker.get(r.ticker) || [];
          const tags = badges(fills.map((b) => b.action_type));
          const open = expanded === r.ticker;
          return (
            <React.Fragment key={r.ticker}>
              <tr
                className="border-b border-slate-100 text-[#000066] cursor-pointer hover:bg-slate-50"
                onClick={() => onToggle(r.ticker)}
              >
                <td className="py-1.5 pr-2 font-mono">
                  <button
                    type="button"
                    className="underline decoration-slate-300 hover:decoration-[#000066]"
                    onClick={(e) => {
                      e.stopPropagation();
                      onOpen(r.ticker);
                    }}
                  >
                    {r.ticker}
                  </button>
                  {tags.map((t) => (
                    <span key={t} className="ml-1 px-1 py-0.5 text-[9px] font-bold rounded bg-slate-100 text-slate-600">
                      {t}
                    </span>
                  ))}
                </td>
                <td className="py-1.5 pr-2">{r.leg_role || '—'}</td>
                {!aggregate && <td className="py-1.5 pr-2 text-right tabular-nums">{num(r.prev_pos, 2)}</td>}
                {!aggregate && <td className="py-1.5 pr-2 text-right tabular-nums">{num(r.prev_close, 2)}</td>}
                <td className="py-1.5 pr-2 text-right tabular-nums">
                  {aggregate ? num(r.trade_days, 0) : num(r.trade_qty, 2)}
                </td>
                {!aggregate && <td className="py-1.5 pr-2 text-right tabular-nums">{num(r.avg_trade_price, 2)}</td>}
                <td className="py-1.5 pr-2 text-right tabular-nums">{num(r.curr_pos, 2)}</td>
                <td className="py-1.5 pr-2 text-right tabular-nums">{num(r.close_price, 2)}</td>
                <td className={`py-1.5 pr-2 text-right tabular-nums ${pnlClass(r.holding_pnl)}`}>{money(r.holding_pnl)}</td>
                <td className={`py-1.5 pr-2 text-right tabular-nums ${pnlClass(r.trading_pnl)}`}>{money(r.trading_pnl)}</td>
                <td className={`py-1.5 pr-2 text-right tabular-nums font-bold ${pnlClass(r.total_pnl)}`}>{money(r.total_pnl)}</td>
                {!aggregate && !hideGreeks && (
                  <td className="py-1.5 text-right tabular-nums text-slate-600">
                    {num(r.eod_delta, 0)} / {num(r.eod_gamma, 2)} / {num(r.eod_vega, 1)} /{' '}
                    {num(r.eod_theta, 1)}
                  </td>
                )}
              </tr>
              {open && fills.length > 0 && (
                <tr className="bg-slate-50">
                  <td colSpan={aggregate ? 8 : 12} className="px-2 py-2">
                    <table className="w-full text-[10px]">
                      <thead>
                        <tr className="text-slate-400">
                          <th className="text-left font-bold pr-2">动作</th>
                          <th className="text-left font-bold pr-2">切片</th>
                          <th className="text-right font-bold pr-2">手数</th>
                          <th className="text-right font-bold pr-2">价格</th>
                          <th className="text-right font-bold">名义</th>
                        </tr>
                      </thead>
                      <tbody>
                        {fills.map((b, i) => (
                          <tr key={`${b.action_type}-${i}`}>
                            <td className="pr-2 font-mono">{b.action_type}</td>
                            <td className="pr-2 text-slate-500">{b.vintage_id || '—'}</td>
                            <td className="pr-2 text-right tabular-nums">{num(b.qty, 2)}</td>
                            <td className="pr-2 text-right tabular-nums">{num(b.trade_price, 2)}</td>
                            <td className="text-right tabular-nums">{money(b.notional)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </td>
                </tr>
              )}
            </React.Fragment>
          );
        })}
      </tbody>
    </table>
  );
}

const QisLedgerPanel: React.FC<{
  params: QisVolRvParams & QisHomParams & {
    strategy_id?: string;
    method?: string;
    target_vol?: number;
    cvar_alpha?: number;
    lookback?: number;
    rebalance?: string | number;
    specs?: string;
    members?: string;
  };
  chartDate: string | null;
}> = ({ params, chartDate }) => {
  const basketMode = params.strategy_id === 'qis_basket';
  const roleChoices = basketMode
    ? ([{ id: 'all', label: '全部' }, { id: 'SUB_STRATEGY', label: '子策略' }] as const)
    : ROLES;
  const [view, setView] = useState<'day' | 'aggregate'>('day');
  const [tradeDate, setTradeDate] = useState<string | null>(null);
  const [role, setRole] = useState<string>('all');
  const [onlyTrades, setOnlyTrades] = useState(false);
  const [data, setData] = useState<QisLedgerResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [drawer, setDrawer] = useState(false);
  const [focus, setFocus] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);

  useEffect(() => {
    if (!chartDate) return;
    setView('day');
    setTradeDate(chartDate);
    setDrawer(true);
  }, [chartDate]);

  const paramKey = JSON.stringify({
    strategy_id: params.strategy_id,
    universe: params.universe,
    tilt: params.tilt,
    book_mode: params.book_mode,
    short_structure: params.short_structure,
    short_strike_mode: params.short_strike_mode,
    target_otm_delta: params.target_otm_delta,
    long_delta_threshold: params.long_delta_threshold,
    hedger_mode: params.hedger_mode,
    option_fee_pct: params.option_fee_pct,
    option_slippage_pct: params.option_slippage_pct,
    futures_fee_pct: params.futures_fee_pct,
    futures_slippage_pct: params.futures_slippage_pct,
    use_vol_bump_tc: params.use_vol_bump_tc,
    fix_tc: params.fix_tc,
    vega_hedge_open: params.vega_hedge_open,
    iv_spread_filter_enabled: params.iv_spread_filter_enabled,
    iv_spread_max: params.iv_spread_max,
    lambda_tilt: params.lambda_tilt,
    l_min: params.l_min,
    l_max: params.l_max,
    rebalance: params.rebalance,
    preset: params.preset,
    inventory_mode: params.inventory_mode,
    deferred_tenor: params.deferred_tenor,
    put_lev_cap: params.put_lev_cap,
    stress_cap: params.stress_cap,
    shock_pct: params.shock_pct,
    method: params.method,
    target_vol: params.target_vol,
    cvar_alpha: params.cvar_alpha,
    lookback: params.lookback,
    basket_rebalance: params.strategy_id === 'qis_basket' ? params.rebalance : undefined,
    specs: params.specs,
    members: params.members,
  });

  useEffect(() => {
    setTradeDate(null);
  }, [paramKey]);

  useEffect(() => {
    const ac = new AbortController();
    setLoading(true);
    setErr(null);
    fetchQisLedger(
      {
        ...params,
        view,
        trade_date: view === 'day' ? tradeDate : null,
      },
      ac.signal,
    )
      .then((res) => {
        setData(res);
        if (view === 'day' && res.trade_date && res.trade_date !== tradeDate) {
          setTradeDate(res.trade_date);
        }
      })
      .catch((e: unknown) => {
        if (ac.signal.aborted) return;
        setErr(e instanceof Error ? e.message : String(e));
      })
      .finally(() => {
        if (!ac.signal.aborted) setLoading(false);
      });
    return () => ac.abort();
    // tradeDate is read; setting it from the response must not refetch the same date.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [paramKey, view, tradeDate]);

  const dates = data?.dates || [];
  const idx = tradeDate ? dates.indexOf(tradeDate) : dates.length - 1;
  const filtered = useMemo(() => {
    const rows = data?.rows || [];
    return rows.filter((r) => {
      if (role !== 'all' && r.leg_role !== role) return false;
      if (!onlyTrades) return true;
      if (view === 'aggregate') return Math.abs(r.trade_days || 0) > 0;
      return Math.abs(r.trade_qty || 0) > 1e-12;
    });
  }, [data, role, onlyTrades, view]);

  const openTicker = (ticker: string) => {
    setFocus(ticker);
    setExpanded(ticker);
    setDrawer(true);
  };

  useEffect(() => {
    if (!drawer) return;
    const prev = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setDrawer(false);
    };
    window.addEventListener('keydown', onKey);
    return () => {
      document.body.style.overflow = prev;
      window.removeEventListener('keydown', onKey);
    };
  }, [drawer]);

  const summary = data?.summary;
  const ratio = summary?.margin_to_nav_ratio;

  const toolbar = (
    <div className="flex flex-wrap items-center gap-2 mb-3">
      <div className="flex rounded-md border border-slate-200 overflow-hidden">
        <button
          type="button"
          className={`px-2 py-1 text-[10px] font-bold ${view === 'day' ? 'bg-[#000066] text-white' : 'bg-white text-slate-600'}`}
          onClick={() => setView('day')}
        >
          单日
        </button>
        <button
          type="button"
          className={`px-2 py-1 text-[10px] font-bold ${view === 'aggregate' ? 'bg-[#000066] text-white' : 'bg-white text-slate-600'}`}
          onClick={() => setView('aggregate')}
        >
          全周期按合约
        </button>
      </div>
      {view === 'day' && (
        <div className="flex items-center gap-1">
          <button
            type="button"
            className="px-2 py-1 text-[10px] font-bold border border-slate-200 rounded disabled:opacity-40"
            disabled={idx <= 0}
            onClick={() => idx > 0 && setTradeDate(dates[idx - 1])}
          >
            &lt; 前一日
          </button>
          <input
            type="date"
            className="text-[11px] border border-slate-200 rounded px-1 py-1"
            value={tradeDate || ''}
            onChange={(e) => e.target.value && setTradeDate(e.target.value)}
          />
          <button
            type="button"
            className="px-2 py-1 text-[10px] font-bold border border-slate-200 rounded disabled:opacity-40"
            disabled={idx < 0 || idx >= dates.length - 1}
            onClick={() => idx >= 0 && idx < dates.length - 1 && setTradeDate(dates[idx + 1])}
          >
            后一日 &gt;
          </button>
        </div>
      )}
      <div className="flex rounded-md border border-slate-200 overflow-hidden">
        {roleChoices.map((r) => (
          <button
            key={r.id}
            type="button"
            className={`px-2 py-1 text-[10px] font-bold ${role === r.id ? 'bg-[#000066] text-white' : 'bg-white text-slate-600'}`}
            onClick={() => setRole(r.id)}
          >
            {r.label}
          </button>
        ))}
      </div>
      <label className="text-[10px] text-slate-600 flex items-center gap-1">
        <input type="checkbox" checked={onlyTrades} onChange={(e) => setOnlyTrades(e.target.checked)} />
        只看有交易
      </label>
      <button
        type="button"
        className="ml-auto inline-flex items-center gap-1 px-2 py-1 text-[10px] font-bold border border-slate-200 rounded"
        onClick={() => downloadCsv(`${basketMode ? 'qis_basket' : 'vol_rv'}_ledger_${view}_${tradeDate || 'all'}.csv`, filtered)}
      >
        <Download size={12} /> CSV
      </button>
    </div>
  );

  const strip = summary && (
    <div className="grid grid-cols-2 md:grid-cols-6 gap-2 mb-3 text-[10px]">
      <div className="rounded border border-slate-200 px-2 py-1.5">
        <div className="text-slate-400 font-bold">Total PnL</div>
        <div className={`font-bold tabular-nums ${pnlClass(summary.total_pnl)}`}>{money(summary.total_pnl)}</div>
        <div className="text-slate-400">持有 {money(summary.holding_pnl)} + 交易 {money(summary.trading_pnl)}</div>
      </div>
      <div className="rounded border border-slate-200 px-2 py-1.5">
        <div className="text-slate-400 font-bold">{view === 'aggregate' ? '有交易的合约日' : '成交笔数'}</div>
        <div className="font-bold tabular-nums text-[#000066]">{summary.n_trades}</div>
      </div>
      <div className="rounded border border-slate-200 px-2 py-1.5">
        <div className="text-slate-400 font-bold">{basketMode ? '希腊值' : '收盘净 Greeks'}</div>
        {basketMode ? (
          <div className="text-slate-500">子策略层面记账，暂不做希腊值分解。</div>
        ) : view === 'day' ? (
          <>
            <div
              className="tabular-nums text-[#000066]"
              title="Dollar Δ = Σ n·δ_F·m·F（当日同到期 F；不÷100）。日终按 Dollar Δ 对齐期货后，账面合计应≈0"
            >
              Dollar Δ {num(summary.eod_delta, 0)}
            </div>
            <div
              className="tabular-nums text-slate-500"
              title="Γ_c：纯二阶 cash gamma = Σ n·γ·m·F²·0.01；ν：IV+1vol；Θ：1日"
            >
              Γ_c {num(summary.eod_gamma, 2)} · ν {num(summary.eod_vega, 1)} · Θ {num(summary.eod_theta, 1)}
            </div>
          </>
        ) : (
          <div className="text-slate-500">全周期只加总盈亏，希腊值看单日。</div>
        )}
      </div>
      <div className="rounded border border-slate-200 px-2 py-1.5">
        <div className="text-slate-400 font-bold">保证金 / NAV</div>
        <div className="font-bold tabular-nums text-[#000066]">
          {ratio == null || !Number.isFinite(ratio) ? '—' : `${(ratio * 100).toFixed(2)}%`}
        </div>
        <div className="text-slate-400 tabular-nums">
          期权空 {money(summary.option_short_margin)} · 期货 {money(summary.futures_margin)}
        </div>
        <div className="text-slate-400">
          {summary.margin_note || (view === 'aggregate' ? '比例是期末日，不是全周期累计' : '费用未计入台账')}
        </div>
      </div>
    </div>
  );

  return (
    <div className="bg-white rounded-lg border border-slate-200 p-4">
      <div className="flex items-center gap-2 mb-2">
        <h3 className="font-bold text-[#000066] text-sm">持仓盈亏台账</h3>
        <button
          type="button"
          className="px-2 py-1 text-[10px] font-bold rounded border border-[#000066] text-[#000066]"
          onClick={() => setDrawer(true)}
        >
          打开完整交易台账
        </button>
        {loading && <span className="text-[10px] text-slate-400">加载中…</span>}
      </div>
      {err && <div className="text-[11px] text-[#D20A10] mb-2">{err}</div>}
      {toolbar}
      {strip}
      {view === 'day' && !loading && !basketMode && (
        <>
          <LedgerFormulaPanel rows={filtered} summary={summary} params={params} />
          <LedgerGreeksCharts rows={filtered} series={data?.greeks_series} />
        </>
      )}
      {view === 'aggregate' && !loading && !basketMode && (
        <LedgerGreeksCharts rows={[]} series={data?.greeks_series} />
      )}
      <div className="overflow-x-auto">
        <LedgerTable
          rows={filtered}
          blotter={data?.blotter || []}
          expanded={expanded}
          onToggle={(t) => setExpanded((cur) => (cur === t ? null : t))}
          onOpen={openTicker}
          aggregate={view === 'aggregate'}
          hideGreeks={basketMode}
        />
        {!loading && filtered.length === 0 && (
          <p className="text-[11px] text-slate-400 py-3">这一天没有持仓。</p>
        )}
      </div>
      <p className="text-[9px] text-slate-400 mt-2">
        {basketMode
          ? '按 (日期, 子策略) 记账。今仓是杠杆后权重，收盘价是子策略净值倍数。持有盈亏 = 当日权重 × 昨日子策略收益 × 昨日 Basket 净值。再平衡只改权重，交易盈亏记 0。首日净值已再基准，持有盈亏为 0。子策略暂不做希腊值分解。'
          : '按 (日期, 合约) 记账。持有盈亏是昨仓盯市，交易盈亏是当日成交相对收盘。费用和滑点不在这张表里。股指期权保证金按中金所卖方公式估算，商品期权不套用。单日视图可看 Greeks 时间序列（Call/Put/Future）与当日横截面；公式面板展开可见算法与当日参数。'}
      </p>

      {drawer && createPortal(
        <div className="fixed inset-0 z-[80] flex justify-end bg-slate-900/40" onClick={() => setDrawer(false)}>
          <div
            className="flex h-full w-full max-w-6xl min-w-0 flex-col bg-white shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="shrink-0 border-b border-slate-100 px-4 pt-4">
              <div className="flex items-center gap-3 mb-2">
                <h3 className="font-bold text-[#000066] text-sm">
                  交易台账 {focus ? `· ${focus}` : ''}
                </h3>
                {focus && (
                  <button type="button" className="text-[11px] font-bold text-[#000066]" onClick={() => setFocus(null)}>
                    全部合约
                  </button>
                )}
                <button type="button" className="ml-auto text-[11px] font-bold text-slate-500" onClick={() => setDrawer(false)}>
                  关闭
                </button>
              </div>
              {toolbar}
              {strip}
            </div>
            <div className="min-h-0 flex-1 overflow-auto px-4 pb-4">
              {view === 'day' && !basketMode && (
                <>
                  <LedgerFormulaPanel
                    rows={focus ? filtered.filter((r) => r.ticker === focus) : filtered}
                    summary={summary}
                    params={params}
                  />
                  {!focus && <LedgerGreeksCharts rows={filtered} series={data?.greeks_series} />}
                </>
              )}
              {view === 'aggregate' && !focus && !basketMode && (
                <LedgerGreeksCharts rows={[]} series={data?.greeks_series} />
              )}
              <LedgerTable
                rows={focus ? filtered.filter((r) => r.ticker === focus) : filtered}
                blotter={data?.blotter || []}
                expanded={expanded}
                onToggle={(t) => setExpanded((cur) => (cur === t ? null : t))}
                onOpen={openTicker}
                aggregate={view === 'aggregate'}
                hideGreeks={basketMode}
              />
            </div>
          </div>
        </div>,
        document.body,
      )}
    </div>
  );
};

export default QisLedgerPanel;
