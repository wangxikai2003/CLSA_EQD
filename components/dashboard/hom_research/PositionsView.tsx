import React, { useEffect, useMemo, useState } from 'react';
import {
  fetchHomLegs, fetchHomPositions, fetchHomVintages, type HomSummary, type Page, type PositionsPage, type Row,
} from '../../../services/api_v1/homResearch';
import { BRAND, UI } from '../../../utils/brand';
import { BUCKET_LABEL, lab, STATUS_LABEL } from './labels';
import type { Drill } from './PnlView';
import { Blotter, LedgerPanel, MarginSeries } from './Ledger';
import { GreeksSeries } from './Research';
import { Card, cny, CsvButton, cumulate, DrillContext, fmt, Kpis, Lines, lots, pct, rows, Segments, Table, useAsync, type Col } from './ui';

const PAGE = 100;
const cpFmt = (v: any) => <span style={{ color: v === 'P' ? BRAND.citicRed : BRAND.blue, fontWeight: 700 }}>{v === 'P' ? 'Put' : 'Call'}</span>;

const Pager: React.FC<{ total: number; offset: number; onChange: (o: number) => void }> = ({ total, offset, onChange }) => (
  <div className="flex items-center gap-2 text-[11px] text-slate-500">
    <button type="button" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - PAGE))} className="px-2 border rounded disabled:opacity-40">上一页</button>
    {total === 0 ? 0 : offset + 1}–{Math.min(total, offset + PAGE)} / {total}
    <button type="button" disabled={offset + PAGE >= total} onClick={() => onChange(offset + PAGE)} className="px-2 border rounded disabled:opacity-40">下一页</button>
  </div>
);

const Err: React.FC<{ e: string | null }> = ({ e }) => (e ? <p className={`${UI.neg} text-xs`}>{e}</p> : null);

const VINTAGE_COLS: Col[] = [
  { key: 'vintage_id', label: 'Vintage', left: true },
  { key: 'open_date', label: '开仓', left: true },
  { key: 'expiry', label: '到期', left: true },
  { key: 'exit_date', label: '退出', left: true, f: (v, r) => `${r.closed_on || v}${r.exit_estimated_calendar ? '*' : ''}` },
  { key: 'entry_dte', label: '入场 DTE' },
  { key: 'n_legs', label: '腿数' },
  { key: 'risk_scale', label: '缩放', f: (v) => fmt(v) },
  { key: 'entry_gross_vega', label: '入场 Gross Vega', f: cny },
  { key: 'moment_exposure', label: '矩暴露', f: cny },
  { key: 'realized_pnl', label: '已实现', f: cny, sign: true },
  { key: 'unrealized_pnl', label: '未实现', f: cny, sign: true },
  { key: 'total_cost', label: '成本', f: cny },
  { key: 'net_pnl', label: '净 P&L', f: cny, sign: true },
];

const LEG_COLS: Col[] = [
  { key: 'contract', label: '合约', left: true },
  { key: 'vintage_id', label: 'Vintage', left: true },
  { key: 'cp', label: '类型', left: true, f: cpFmt },
  { key: 'strike', label: 'K' },
  { key: 'bucket', label: '档位', left: true, f: (v) => lab(BUCKET_LABEL, v) },
  { key: 'lots', label: '手数', f: lots, sign: true },
  { key: 'multiplier', label: '乘数' },
  { key: 'entry_dte', label: '入场 DTE' },
  { key: 'entry_mark', label: '入场收盘', f: (v) => fmt(v) },
  { key: 'entry_price', label: '入场成交', f: (v, r) => `${fmt(v)}${r.entry_estimated ? '（估）' : ''}` },
  { key: 'entry_iv', label: '入场 IV', f: (v) => pct(v, 1) },
  { key: 'entry_delta', label: '入场 Δ', f: (v) => fmt(v, 3) },
  { key: 'entry_gamma', label: '入场 Γ', f: (v) => fmt(v, 5) },
  { key: 'entry_vega', label: '入场 ν', f: (v) => fmt(v, 1) },
  { key: 'entry_theta', label: '入场 Θ', f: (v) => fmt(v, 3) },
  { key: 'exit_price', label: '退出成交', f: (v) => fmt(v) },
  { key: 'exit_dte', label: '退出 DTE' },
  { key: 'exit_reason', label: '退出原因', left: true, f: (v) => (v ? lab(STATUS_LABEL, v) : '存续') },
  { key: 'option_mtm', label: 'MTM', f: cny, sign: true },
  { key: 'total_cost', label: '成本', f: cny },
  { key: 'net_pnl', label: '净 P&L', f: cny, sign: true },
];

const POS_COLS: Col[] = [
  { key: 'date', label: '日期', left: true },
  { key: 'contract', label: '合约', left: true },
  { key: 'lots', label: '手数', f: lots, sign: true },
  { key: 'state', label: '状态', left: true, f: (_v, r) => (r.exit_date_actual === r.date ? '当日退出' : '存续') },
  { key: 'mark', label: 'Mark', f: (v) => fmt(v) },
  { key: 'iv', label: 'IV', f: (v) => pct(v, 1) },
  { key: 'F', label: '远期', f: (v) => fmt(v, 1) },
  { key: 'days', label: '剩余日历日', f: (v) => fmt(v, 0) },
  { key: 'raw_delta', label: 'Δ', f: (v) => fmt(v, 3) },
  { key: 'dollar_delta', label: 'Dollar-Δ', f: cny, sign: true },
  { key: 'gamma', label: 'Gamma', f: cny, sign: true },
  { key: 'vega', label: 'Vega', f: cny, sign: true },
  { key: 'theta', label: 'Theta', f: cny, sign: true },
  { key: 'market_value', label: '市值', f: cny, sign: true },
  { key: 'unrealized_pnl', label: '未实现', f: cny, sign: true },
  { key: 'daily_pnl', label: '日 P&L', f: cny, sign: true },
];

/** A leg closed today has no end-of-day exposure left. */
const eodLeg = (r: Row): Row => (r.exit_date_actual === r.date
  ? { ...r, dollar_delta: 0, gamma: 0, vega: 0, theta: 0, market_value: 0, unrealized_pnl: 0 } : r);

const Detail: React.FC<{ id: string; vintage?: string; contract?: string; onClose: () => void; onVintage: (v: string) => void }> = ({
  id, vintage, contract, onClose, onVintage,
}) => {
  const [offset, setOffset] = useState(0);
  useEffect(() => setOffset(0), [vintage, contract]);
  const q = vintage ? { vintage_id: vintage } : { contract };
  const legs = useAsync(() => fetchHomLegs(id, { ...q, limit: 1000 }), [id, vintage, contract]);
  const pos = useAsync<PositionsPage>(() => fetchHomPositions(id, { ...q, limit: 5000 }), [id, vintage, contract]);
  const all = useMemo(() => (pos.data?.items || []).map(eodLeg), [pos.data]);
  const series = useMemo(() => {
    const m = new Map<string, Row>();
    all.forEach((r) => {
      const o = m.get(r.date) || { date: r.date, daily_pnl: 0, vega: 0 };
      o.daily_pnl += r.daily_pnl || 0;
      o.vega += r.vega || 0;
      m.set(r.date, o);
    });
    return cumulate([...m.values()].sort((a, b) => a.date.localeCompare(b.date)), ['daily_pnl']);
  }, [all]);
  return (
    <Card title={vintage ? `Vintage ${vintage}` : `合约 ${contract}`}
      hint={vintage ? '单个 Vintage 的入场、退出与逐日持仓。入场 Greeks 为期权原始单位。' : '该合约在各 Vintage 中的记录，点击行跳转到 Vintage。'}
      right={<button type="button" onClick={onClose} className="text-xs text-slate-500 underline">关闭</button>}>
      <Err e={legs.err || pos.err} />
      <Table cols={LEG_COLS} data={legs.data?.items || []} empty={legs.loading ? '加载中…' : '暂无数据'}
        onRow={contract && !vintage ? (r) => onVintage(r.vintage_id) : undefined} />
      {series.length > 1 && (
        <div className="mt-3"><Lines data={series} height={180} series={[{ key: 'daily_pnl', label: '累计期权 MTM' }, { key: 'vega', label: 'Vega', color: BRAND.navy40, dash: true }]} /></div>
      )}
      <div className="flex justify-end my-2"><Pager total={all.length} offset={offset} onChange={setOffset} /></div>
      <Table cols={vintage ? POS_COLS : [POS_COLS[0], { key: 'vintage_id', label: 'Vintage', left: true }, ...POS_COLS.slice(2)]}
        data={all.slice(offset, offset + PAGE)} empty={pos.loading ? '加载中…' : '暂无逐日记录'} />
    </Card>
  );
};

export const PositionsView: React.FC<{ s: HomSummary; drill: Drill | null }> = ({ s, drill }) => {
  const dates: string[] = s.daily.date;
  const last = dates[dates.length - 1];
  const [date, setDate] = useState(drill?.date || last);
  const [vintage, setVintage] = useState<string | undefined>(drill?.vintage_id);
  const [contract, setContract] = useState<string | undefined>(drill?.contract);
  const [mode, setMode] = useState('day');
  const [view, setView] = useState('contract');
  const [offset, setOffset] = useState(0);
  const [vOffset, setVOffset] = useState(0);

  const idx = Math.max(0, dates.indexOf(date));
  const day = dates[idx];
  const d = (k: string) => s.daily[k]?.[idx];

  const pos = useAsync<PositionsPage>(() => fetchHomPositions(s.id, { date: day, offset, limit: PAGE }), [s.id, day, offset]);
  const vins = useAsync<Page>(() => fetchHomVintages(s.id, mode === 'day' ? { date: day, offset: vOffset, limit: PAGE } : { offset: vOffset, limit: PAGE }), [s.id, mode, mode === 'day' ? day : '', vOffset]);

  const hedge = useMemo(() => rows(s.daily, ['hedge_target', 'hedge_qty', 'vintages_live', 'contracts_live', 'option_lots_net', 'hedge_contract', 'hedge_price', 'futures_traded', 'hedge_roll', 'futures_mtm', 'cost_futures_fee', 'cost_futures_slippage', 'cost_roll']), [s]);
  const trades = useMemo(() => hedge.filter((r) => r.futures_traded).reverse().map((r) => ({ ...r, fc: (r.cost_futures_fee || 0) + (r.cost_futures_slippage || 0) + (r.cost_roll || 0) })), [hedge]);
  const go = (i: number) => { setDate(dates[Math.min(dates.length - 1, Math.max(0, i))]); setOffset(0); setVOffset(0); };
  const typed = (v: string) => {
    if (!v) return;
    const j = dates.findIndex((x) => x >= v);
    go(j < 0 ? dates.length - 1 : j);
  };

  const pick = (d: string) => { const j = dates.indexOf(d); if (j >= 0) go(j); };

  return (
    <DrillContext.Provider value={pick}>
    <div className="space-y-4">
      {(vintage || contract) && (
        <Detail id={s.id} vintage={vintage} contract={contract} onVintage={(v) => setVintage(v)}
          onClose={() => { if (vintage && contract) setVintage(undefined); else { setVintage(undefined); setContract(undefined); } }} />
      )}

      <Card title="持仓日期" right={
        <div className="flex items-center gap-2 text-xs">
          <button type="button" aria-label="前一日" onClick={() => go(idx - 1)} className="px-2 py-1 border rounded">‹</button>
          <input aria-label="持仓日期" type="date" className={`${UI.input} px-2 py-1`} value={day} min={dates[0]} max={last} onChange={(e) => typed(e.target.value)} />
          <button type="button" aria-label="后一日" onClick={() => go(idx + 1)} className="px-2 py-1 border rounded">›</button>
        </div>
      } hint={`第 ${idx + 1} / ${dates.length} 个交易日`}>
        <input aria-label="日期滑块" type="range" className="w-full mb-3 accent-[#000066]" min={0} max={dates.length - 1} value={idx} onChange={(e) => go(Number(e.target.value))} />
        <Kpis items={[
          { label: '存续 Vintage', value: fmt(d('vintages_live'), 0), note: `新开 ${d('vintages_open') ?? 0} · 退出 ${d('vintages_exit') ?? 0}` },
          { label: '期权合约数', value: fmt(d('contracts_live'), 0), note: `${d('legs_live') ?? 0} 条腿` },
          { label: '期权净手数', value: lots(d('option_lots_net')), raw: d('option_lots_net') },
          { label: '期权 Dollar-Δ', value: cny(d('option_dollar_delta')), raw: d('option_dollar_delta') },
          { label: '期货 Dollar-Δ', value: cny(d('futures_dollar_delta')), raw: d('futures_dollar_delta') },
          { label: '净 Dollar-Δ', value: cny(d('net_dollar_delta')), raw: d('net_dollar_delta') },
          { label: '期货合约', value: d('hedge_contract') || '—' },
          { label: '目标 / 实际期货', value: `${fmt(d('hedge_target'), 2)} / ${lots(d('hedge_qty'))}` },
          { label: 'Gamma', value: cny(d('gamma')), raw: d('gamma') },
          { label: 'Vega', value: cny(d('vega')), raw: d('vega') },
          { label: 'Theta', value: cny(d('theta')), raw: d('theta') },
          { label: 'NAV', value: cny(d('nav')) },
        ]} />
      </Card>

      <Card title="持仓盈亏台账" hint="QIS 口径的逐合约台账。点击成交查看对应 Vintage。">
        <LedgerPanel s={s} initialDate={day} onVintage={(v) => { setContract(undefined); setVintage(v); }} onContract={(c) => { setVintage(undefined); setContract(c); }} />
      </Card>

      <Card title="当日期权持仓" hint="点击合约查看该合约全部记录。Greeks 与市值为日终口径，当日退出的腿只保留日 P&L。期货对冲见上方指标和台账。" right={
        <Segments name="持仓视图" value={view} onChange={setView} items={[{ key: 'contract', label: '按合约汇总' }, { key: 'leg', label: '按 Vintage 腿' }]} />
      }>
        <Err e={pos.err} />
        {view === 'contract' ? (
          <Table data={pos.data?.by_contract || []} empty={pos.loading ? '加载中…' : '当日无持仓'} onRow={(r) => { setVintage(undefined); setContract(r.contract); }} cols={[
            { key: 'contract', label: '合约', left: true }, { key: 'cp', label: '类型', left: true, f: cpFmt }, { key: 'strike', label: 'K' },
            { key: 'expiry', label: '到期', left: true }, { key: 'vintages', label: 'Vintage' },
            { key: 'lots', label: '净手数', f: lots, sign: true }, { key: 'mark', label: 'Mark', f: (v) => fmt(v) },
            { key: 'market_value', label: '市值', f: cny, sign: true }, { key: 'dollar_delta', label: 'Dollar-Δ', f: cny, sign: true },
            { key: 'gamma', label: 'Gamma', f: cny, sign: true }, { key: 'vega', label: 'Vega', f: cny, sign: true },
            { key: 'theta', label: 'Theta', f: cny, sign: true }, { key: 'unrealized_pnl', label: '未实现', f: cny, sign: true },
            { key: 'daily_pnl', label: '日 P&L', f: cny, sign: true },
          ]} />
        ) : (
          <>
            <Table data={(pos.data?.items || []).map(eodLeg)} empty={pos.loading ? '加载中…' : '当日无持仓'} onRow={(r) => { setContract(undefined); setVintage(r.vintage_id); }}
              cols={[{ key: 'vintage_id', label: 'Vintage', left: true }, { key: 'bucket', label: '档位', left: true, f: (v) => lab(BUCKET_LABEL, v) }, ...POS_COLS.slice(1)]} />
            <div className="flex justify-end mt-2"><Pager total={pos.data?.total || 0} offset={offset} onChange={setOffset} /></div>
          </>
        )}
      </Card>

      <Card title="Vintage 列表" hint="点击查看每条腿。* 表示退出日超出数据末端，按工作日估计。" right={
        <Segments name="Vintage 范围" value={mode} onChange={(m) => { setMode(m); setVOffset(0); }} items={[{ key: 'day', label: '当日存续' }, { key: 'all', label: '全部' }]} />
      }>
        <Err e={vins.err} />
        <Table cols={VINTAGE_COLS} data={vins.data?.items || []} empty={vins.loading ? '加载中…' : '暂无 Vintage'}
          onRow={(r) => { setContract(undefined); setVintage(r.vintage_id); }} active={(r) => r.vintage_id === vintage} />
        <div className="flex justify-end mt-2"><Pager total={vins.data?.total || 0} offset={vOffset} onChange={setVOffset} /></div>
      </Card>

      <div className="grid xl:grid-cols-2 gap-4">
        <Card title="期货对冲手数">
          <Lines data={hedge} yFmt={(v) => fmt(v, 1)} series={[{ key: 'hedge_qty', label: '实际' }, { key: 'hedge_target', label: '目标', color: BRAND.navy40, dash: true }]} />
        </Card>
        <Card title="持仓规模">
          <Lines data={hedge} yFmt={(v) => fmt(v, 0)} series={[
            { key: 'vintages_live', label: '存续 Vintage' }, { key: 'contracts_live', label: '期权合约数', color: BRAND.navy40 },
            { key: 'option_lots_net', label: '期权净手数', color: BRAND.citicRed },
          ]} />
        </Card>
      </div>

      <Card title="期货交易记录" right={<CsvButton name={`hom_futures_${s.id}.csv`} cols={['date', 'hedge_contract', 'hedge_target', 'hedge_qty', 'futures_traded', 'hedge_price', 'hedge_roll', 'futures_mtm', 'fc']} data={trades} />}>
        <Table maxH={280} data={trades} empty="无期货交易" onRow={(r) => go(dates.indexOf(r.date))} cols={[
          { key: 'date', label: '日期', left: true }, { key: 'hedge_contract', label: '合约', left: true },
          { key: 'hedge_target', label: '目标', f: (v) => fmt(v) }, { key: 'hedge_qty', label: '实际', f: lots },
          { key: 'futures_traded', label: '成交手数', f: lots }, { key: 'hedge_price', label: '价格', f: (v) => fmt(v, 1) },
          { key: 'hedge_roll', label: '换月', f: (v) => (v ? '是' : '') }, { key: 'futures_mtm', label: '期货 MTM', f: cny, sign: true },
          { key: 'fc', label: '期货成本', f: cny },
        ]} />
      </Card>

      <Blotter s={s} onVintage={(v) => { setContract(undefined); setVintage(v); }} />
      <GreeksSeries />
      <MarginSeries />
    </div>
    </DrillContext.Provider>
  );
};
