import React, { useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import { fetchHomBlotter, fetchHomLedger, type HomLedger, type HomSummary, type Row } from '../../../services/api_v1/homResearch';
import { BRAND, UI } from '../../../utils/brand';
import { ACTION_LABEL, BUCKET_LABEL, BUCKET_ORDER, costModeOf, costModeText, hedgeText, lab, REGIME_LABEL, ROLE_LABEL } from './labels';
import { GreeksCross, useResearch } from './Research';
import { Card, cny, CsvButton, fmt, Kpis, Lines, Notice, pct, seriesRows, signClass, Table, Toggles, useAsync, type Col } from './ui';

const roleText = (r: Row) => (r.asset_type === 'FUTURE' ? 'Hedge Fut' : `${lab(ROLE_LABEL, r.leg_role)} · ${lab(BUCKET_LABEL, r.bucket)}`);
const px = (v: any) => fmt(v, 2);
const qty = (v: any) => fmt(v, v != null && !Number.isInteger(v) ? 2 : 0);

const DAY_COLS: Col[] = [
  { key: 'ticker', label: '合约', left: true, f: (v, r) => <span className="font-mono">{v}{(r.tags || []).map((t: string) => <span key={t} className="ml-1 px-1 rounded bg-slate-100 text-slate-600 text-[9px] font-bold">{t}</span>)}</span> },
  { key: 'leg_role', label: '角色', left: true, f: (_v, r) => roleText(r) },
  { key: 'prev_pos', label: '昨仓', f: qty, sign: true },
  { key: 'prev_close', label: '昨收', f: px },
  { key: 'trade_qty', label: '今日成交', f: (v, r) => (r.gross_trade_qty && !v ? `0（净，总 ${qty(r.gross_trade_qty)}）` : qty(v)) },
  { key: 'avg_trade_price', label: '成交均价', f: px },
  { key: 'curr_pos', label: '今仓', f: qty, sign: true },
  { key: 'close_price', label: '收盘价', f: px },
  { key: 'holding_pnl', label: '持有盈亏', f: cny, sign: true },
  { key: 'trading_pnl', label: '交易盈亏', f: cny, sign: true },
  { key: 'fee', label: '费用', f: cny },
  { key: 'total_pnl', label: '总盈亏', f: cny, sign: true },
  { key: 'iv', label: 'IV', f: (v) => pct(v, 1) },
  { key: 'eod_delta', label: 'Dollar Δ', f: cny },
  { key: 'eod_gamma', label: 'Γ_c', f: cny },
  { key: 'eod_vega', label: 'ν', f: cny },
  { key: 'eod_theta', label: 'Θ', f: cny },
  { key: 'vintages', label: 'Vintage' },
];
const AGG_COLS: Col[] = [
  DAY_COLS[0], DAY_COLS[1],
  { key: 'trade_days', label: '有交易天数' }, { key: 'vintages', label: 'Vintage' },
  { key: 'curr_pos', label: '期末仓', f: qty, sign: true }, { key: 'close_price', label: '最后收盘', f: px },
  ...DAY_COLS.slice(8, 12),
];
const FILL_COLS: Col[] = [
  { key: 'trade_date', label: '日期', left: true },
  { key: 'ticker', label: '合约', left: true },
  { key: 'action_type', label: '动作', left: true, f: (v) => lab(ACTION_LABEL, v) },
  { key: 'vintage_id', label: 'Vintage', left: true },
  { key: 'leg_role', label: '角色', left: true, f: (_v, r) => roleText(r) },
  { key: 'qty', label: '手数', f: qty, sign: true },
  { key: 'mark', label: '收盘价', f: px },
  { key: 'trade_price', label: '成交价', f: (v, r) => `${px(v)}${r.estimated && v !== r.mark ? '（估）' : ''}` },
  { key: 'notional', label: '成交金额', f: cny },
  { key: 'cost', label: '成本', f: cny },
  { key: 'dte', label: 'DTE' },
];
const FILL_CSV = FILL_COLS.map((c) => c.key);

const Strip: React.FC<{ L: HomLedger }> = ({ L }) => {
  const s = L.summary;
  return (
    <Kpis items={[
      { label: '总盈亏', value: cny(s.total_pnl), raw: s.total_pnl, note: `组合账面 ${cny(s.book_net_pnl)}` },
      { label: '持有盈亏', value: cny(s.holding_pnl), raw: s.holding_pnl },
      { label: '交易盈亏', value: cny(s.trading_pnl), raw: s.trading_pnl, note: `费用 ${cny(s.fee)}` },
      { label: L.view === 'day' ? '成交笔数' : '有交易的合约日', value: fmt(s.n_trades, 0) },
      { label: '收盘净 Greeks', value: L.view === 'day' ? `Δ ${cny(s.eod_delta)}` : '看单日', raw: s.eod_delta,
        note: L.view === 'day' ? `Γ ${cny(s.eod_gamma)} ν ${cny(s.eod_vega)} Θ ${cny(s.eod_theta)}` : undefined },
      { label: '保证金 / NAV', value: pct(s.margin_to_nav_ratio), note: `期权空 ${cny(s.option_short_margin)} 期货 ${cny(s.futures_margin)}` },
    ]} />
  );
};

const HedgeLine: React.FC<{ s: HomSummary; date: string }> = ({ s, date }) => {
  const i = s.daily.date.indexOf(date);
  if (i < 0) return null;
  const d = (k: string) => s.daily[k]?.[i];
  const code = d('hedge_contract');
  const target = d('hedge_target') || 0;
  return (
    <p className="text-[11px] text-slate-600" data-testid="hom-hedge-line">
      <b className="text-[#000066]">{hedgeText(s.config)}</b>
      {' · '}期权 Δ <span className="font-mono">{cny(d('option_dollar_delta'))}</span>
      {' · '}期货 Δ <span className="font-mono">{cny(d('futures_dollar_delta'))}</span>
      {' · '}对冲后净 Δ <b className="font-mono">{cny(d('net_dollar_delta'))}</b>
      {code ? ` · ${code} 实际 ${qty(d('hedge_qty'))} 手（目标 ${fmt(target, 2)} 手）`
        : s.config.hedge?.enabled !== false && target ? ` · 今日无期货持仓（目标 ${fmt(target, 2)} 手）` : ''}
    </p>
  );
};

export const LedgerPanel: React.FC<{ s: HomSummary; initialDate?: string; onVintage?: (v: string) => void; onContract?: (c: string) => void; greeks?: boolean }> = ({
  s, initialDate, onVintage, onContract, greeks = true,
}) => {
  const dates: string[] = s.daily.date;
  const snap = (d?: string) => { if (!d) return dates[dates.length - 1]; return dates.find((x) => x >= d) || dates[dates.length - 1]; };
  const [view, setView] = useState<'day' | 'aggregate'>('day');
  const [date, setDate] = useState(snap(initialDate));
  const [role, setRole] = useState('all');
  const [onlyTrades, setOnly] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => { setDate(snap(initialDate)); setView('day'); setOpen(null); }, [initialDate, s.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const res = useAsync(() => fetchHomLedger(s.id, view === 'day' ? { view, trade_date: date } : { view }), [s.id, view, view === 'day' ? date : '']);
  const L = res.data && res.data.id === s.id && res.data.view === view ? res.data : null;
  const focus = useAsync<HomLedger | null>(() => (open && view === 'aggregate' ? fetchHomLedger(s.id, { view: 'aggregate', ticker: open }) : Promise.resolve(null)), [s.id, view, open]);

  const all = useMemo((): Row[] => {
    if (!L) return [];
    const tags: Record<string, Set<string>> = {};
    L.blotter.forEach((b) => {
      const t = ({ OPEN_NEW_VINTAGE: 'NEW', CLOSE_ROLL: 'EXIT', EXPIRY_SETTLE: 'EXPIRY', FUTURES_ROLL: 'ROLL', LIQUIDATION: 'LIQ' } as Record<string, string>)[b.action_type];
      if (t) (tags[b.ticker] ||= new Set()).add(t);
    });
    const rows: Row[] = L.rows.map((r) => ({ ...r, tags: [...(tags[r.ticker] || [])] }));
    return L.view === 'aggregate' ? rows.sort((a, b) => Math.abs(b.total_pnl) - Math.abs(a.total_pnl))
      : rows.sort((a, b) => Number(b.asset_type === 'FUTURE') - Number(a.asset_type === 'FUTURE'));
  }, [L]);
  const shown = all.filter((r) => (role === 'all' || r.leg_role === role || r.bucket === role) && (!onlyTrades || (view === 'day' ? r.n_trades > 0 : r.trade_days > 0)));
  const fills = !open ? [] : view === 'day' ? (L?.blotter || []).filter((b) => b.ticker === open) : (focus.data?.blotter || []).filter((b) => b.ticker === open);
  const idx = dates.indexOf(date);
  const cols = view === 'day' ? DAY_COLS : AGG_COLS;
  const roles = [{ key: 'all', label: '全部' }, ...Object.entries(ROLE_LABEL).map(([key, label]) => ({ key, label })),
    ...BUCKET_ORDER.filter((b) => all.some((r) => r.bucket === b) || role === b).map((b) => ({ key: b, label: BUCKET_LABEL[b] }))];

  return (
    <div className="space-y-3" data-testid="hom-ledger">
      <div className="flex flex-wrap items-center gap-2">
        <Toggles label="视图" items={[{ key: 'day', label: '单日' }, { key: 'aggregate', label: '全周期按合约' }]} value={view} onChange={(k) => { setView(k as any); setOpen(null); }} />
        {view === 'day' && (
          <div className="flex items-center gap-1 text-[10px]">
            <button type="button" disabled={idx <= 0} onClick={() => setDate(dates[idx - 1])} className="px-2 py-1 border border-slate-200 rounded font-bold disabled:opacity-40">&lt; 前一日</button>
            <input type="date" aria-label="台账日期" className={`${UI.input} px-1 py-0.5`} value={date} min={dates[0]} max={dates[dates.length - 1]} onChange={(e) => e.target.value && setDate(snap(e.target.value))} />
            <button type="button" disabled={idx >= dates.length - 1} onClick={() => setDate(dates[idx + 1])} className="px-2 py-1 border border-slate-200 rounded font-bold disabled:opacity-40">后一日 &gt;</button>
          </div>
        )}
        <Toggles label="角色" items={roles} value={role} onChange={setRole} />
        <label className="text-[10px] text-slate-600 flex items-center gap-1"><input type="checkbox" className="accent-[#000066]" checked={onlyTrades} onChange={(e) => setOnly(e.target.checked)} />只看有交易</label>
        <div className="ml-auto flex items-center gap-2">
          {res.loading && <span className={UI.subtitle}>加载中…</span>}
          <CsvButton name={`hom_ledger_${s.id}_${view}_${view === 'day' ? date : 'all'}.csv`} cols={['trade_date', 'bucket', ...cols.map((c) => c.key)]} data={shown} />
        </div>
      </div>
      {res.err && <p className={`${UI.neg} text-xs`}>{res.err}</p>}
      {L?.notices?.map((n) => <Notice key={n}>{n}</Notice>)}
      {L && <Strip L={L} />}
      {L?.view === 'day' && <HedgeLine s={s} date={L.trade_date} />}
      <Table cols={cols} data={shown} maxH={460} onRow={(r) => setOpen(open === r.ticker ? null : r.ticker)} active={(r) => r.ticker === open}
        empty={res.loading ? '加载中…' : '没有符合条件的持仓'} />
      {open && (
        <div className="bg-slate-50 rounded p-2" data-testid="hom-ledger-fills">
          <div className="flex items-center gap-3 mb-1 text-[11px]">
            <b className="text-[#000066]">{open} 成交明细</b>
            {onContract && all.find((r) => r.ticker === open)?.asset_type === 'OPTION' && <button type="button" className="underline text-[#000066]" onClick={() => onContract(open)}>查看合约历史</button>}
            <div className="ml-auto"><CsvButton name={`hom_fills_${open}.csv`} cols={FILL_CSV} data={fills} /></div>
          </div>
          <Table cols={FILL_COLS} data={fills} maxH={260} empty={focus.loading ? '加载中…' : '当日无成交'}
            onRow={onVintage ? (r) => r.vintage_id && onVintage(r.vintage_id) : undefined} />
        </div>
      )}
      {greeks && L?.view === 'day' && <GreeksCross rows={shown} />}
      <details className="text-[10px] text-slate-500">
        <summary className="cursor-pointer font-bold text-[#000066]">台账口径</summary>
        <ul className="list-disc pl-4 mt-1 space-y-0.5">
          <li>按（日期, 合约）汇总各 Vintage 的腿。持有盈亏 = 昨仓 × (今收 − 昨收) × 乘数。</li>
          <li>交易盈亏 = 当日成交相对收盘价的差额，即期权价差和滑点、期货滑点；费用为手续费与平仓、换月附加费。</li>
          <li>总盈亏 = 持有盈亏 + 交易盈亏 − 费用，全账户合计等于组合当日净 P&L。上方汇总为全账户口径。</li>
          <li>当前成本模式：{costModeText(costModeOf(s.config))}。</li>
          <li>Greeks：Dollar Δ = n·δ·m·F；Γ_c = n·γ·m·F²·0.01；ν = n·ν/100·m；Θ = n·Θ₁d·m。</li>
          <li>期货 Dollar Δ 取自回测引擎记录的期货敞口；全账户收盘净 Greeks 与组合当日记录一致。</li>
          <li>保证金按中金所卖方公式估算：|空头手数|·m·(收盘价 + max(12%·标的 − 虚值额, 7%·标的))；期货 = |手数|·m·价格·12%。全周期视图显示期末日比例。</li>
        </ul>
      </details>
    </div>
  );
};

export const LedgerDrawer: React.FC<{ s: HomSummary; date: string; onClose: () => void; onFull: (d: string) => void }> = ({ s, date, onClose, onFull }) => {
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', k);
    return () => window.removeEventListener('keydown', k);
  }, [onClose]);
  const i = s.daily.date.indexOf(date);
  const d = (k: string) => s.daily[k]?.[i];
  const reg = useResearch().data?.regime_series;
  const regimes = reg ? Object.keys(reg).filter((k) => k !== 'dates' && reg[k][i]) : [];
  return createPortal(
    <div className="fixed inset-0 z-[80] flex justify-end bg-slate-900/40" onClick={onClose} data-testid="hom-ledger-drawer">
      <div role="dialog" aria-label="交易台账" className="flex h-full w-full max-w-6xl min-w-0 flex-col bg-white shadow-xl" style={{ color: BRAND.ink }} onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center gap-3 border-b border-slate-100 px-4 py-3">
          <h3 className={`${UI.title} text-sm`}>交易台账 · 图表选中 {date}</h3>
          <span className={UI.subtitle}>
            标的 {fmt(d('spot'), 1)} · NAV {cny(d('nav'))} · 净 P&L <b className={signClass(d('net_pnl'))}>{cny(d('net_pnl'))}</b>
            {regimes.length > 0 && <> · 市场状态：{regimes.map((r) => lab(REGIME_LABEL, r)).join('、')}</>}
          </span>
          <button type="button" className="ml-auto text-[11px] font-bold text-[#000066] underline" onClick={() => onFull(date)}>到 Positions 查看</button>
          <button type="button" className="text-[11px] font-bold text-slate-500" onClick={onClose}>关闭</button>
        </div>
        <div className="min-h-0 flex-1 overflow-auto p-4"><LedgerPanel s={s} initialDate={date} /></div>
      </div>
    </div>,
    document.body,
  );
};

const PAGE = 100;
export const Blotter: React.FC<{ s: HomSummary; onVintage: (v: string) => void }> = ({ s, onVintage }) => {
  const [off, setOff] = useState(0);
  const [action, setAction] = useState('all');
  const [q, setQ] = useState('');
  const [ticker, setTicker] = useState('');
  const res = useAsync(() => fetchHomBlotter(s.id, { offset: off, limit: PAGE, action: action === 'all' ? undefined : action, ticker: ticker || undefined }),
    [s.id, off, action, ticker]);
  const total = res.data?.total || 0;
  return (
    <Card title="全部成交明细" hint="按时间倒序。点击期权成交查看对应 Vintage。" right={<div className="flex flex-wrap items-center gap-2">
      <Toggles items={[{ key: 'all', label: '全部' }, ...Object.entries(res.data?.actions || {}).map(([k, n]) => ({ key: k, label: `${lab(ACTION_LABEL, k)} ${n}` }))]}
        value={action} onChange={(k) => { setAction(k); setOff(0); }} />
      <input aria-label="按合约筛选成交" placeholder="合约代码" className={`${UI.input} px-2 py-0.5 text-[10px] w-40`} value={q}
        onChange={(e) => setQ(e.target.value)} onBlur={() => { setTicker(q.trim()); setOff(0); }} onKeyDown={(e) => e.key === 'Enter' && (setTicker(q.trim()), setOff(0))} />
      <CsvButton label="本页 CSV" name={`hom_blotter_${s.id}_${off}.csv`} cols={FILL_CSV} data={res.data?.items || []} />
    </div>}>
      {res.err && <p className={`${UI.neg} text-xs`}>{res.err}</p>}
      <Table cols={FILL_COLS} data={res.data?.items || []} maxH={360} empty={res.loading ? '加载中…' : '无成交'} onRow={(r) => r.vintage_id && onVintage(r.vintage_id)} />
      <div className="flex justify-end items-center gap-2 text-[11px] text-slate-500 mt-2">
        <button type="button" disabled={!off} onClick={() => setOff(Math.max(0, off - PAGE))} className="px-2 border rounded disabled:opacity-40">上一页</button>
        {total ? off + 1 : 0}–{Math.min(total, off + PAGE)} / {total}
        <button type="button" disabled={off + PAGE >= total} onClick={() => setOff(off + PAGE)} className="px-2 border rounded disabled:opacity-40">下一页</button>
      </div>
    </Card>
  );
};

export const MarginSeries: React.FC = () => {
  const m = useResearch().data?.margin;
  const d = useMemo(() => seriesRows(m), [m]);
  if (!m) return null;
  return (
    <Card title="保证金占用" hint="按中金所卖方期权公式与期货 12% 估算，右轴为合计占当日 NAV 比例。">
      <Lines data={d} rFmt={(v) => pct(v, 1)} series={[
        { key: 'option_short_margin', label: '期权空头保证金' }, { key: 'futures_margin', label: '期货保证金', color: BRAND.navy40 },
        { key: 'margin_to_nav_ratio', label: '保证金 / NAV（右轴）', color: BRAND.citicRed, right: true, dash: true },
      ]} />
    </Card>
  );
};
