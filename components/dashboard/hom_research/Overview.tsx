import React, { useMemo, useState } from 'react';
import type { HomExperimentMeta, HomSummary, Row } from '../../../services/api_v1/homResearch';
import { BRAND, UI } from '../../../utils/brand';
import { ComparePicker, CompareTable, NavChart, useCompare } from './Compare';
import { BUCKET_LABEL, costModeOf, costModeText, EXPOSURE_LABELS, hedgeText, lab, REGIME_LABEL, SIZING_LABEL, WEIGHT_LABEL } from './labels';
import { LedgerPanel } from './Ledger';
import { MetricsPanel, useResearch } from './Research';
import { Card, cny, cumulate, fmt, Kpis, Lines, pct, rows, signClass, Table, Tag } from './ui';

const two = (v: any) => fmt(v, 2);
const sci = (v: any) => (typeof v === 'number' ? v.toExponential(1) : '—');

export const ExposureTable: React.FC<{ s: HomSummary; keys?: string[] }> = ({ s, keys }) => {
  const list = (keys ? EXPOSURE_LABELS.filter(([k]) => keys.includes(k)) : EXPOSURE_LABELS).map(([k, label, unit]) => ({
    label, unit, latest: s.exposure.latest[k], average: s.exposure.average[k], max_abs: s.exposure.max_abs[k],
    theo: s.theoretical?.exposure.average[k],
  }));
  return (
    <Table
      maxH={560}
      data={list}
      cols={[
        { key: 'label', label: '暴露', left: true },
        { key: 'unit', label: '口径', left: true },
        { key: 'latest', label: '期末', f: cny, sign: true },
        { key: 'average', label: '平均', f: cny, sign: true },
        { key: 'max_abs', label: '最大绝对值', f: cny },
        ...(s.theoretical ? [{ key: 'theo', label: '理论组合平均', f: cny, sign: true }] : []),
      ]}
    />
  );
};

const MonthlyTable: React.FC<{ monthly: Record<string, number>; yearly: Record<string, number> }> = ({ monthly, yearly }) => {
  const years = Object.keys(yearly || {}).sort();
  return (
    <div className="overflow-auto">
      <table className="w-full text-[11px] font-mono tabular-nums text-right">
        <thead className="text-slate-500">
          <tr>
            <th className="text-left px-1">年份</th>
            {Array.from({ length: 12 }, (_, i) => <th key={i} className="px-1">{i + 1}月</th>)}
            <th className="px-1">全年</th>
          </tr>
        </thead>
        <tbody>
          {years.map((y) => (
            <tr key={y} className="border-t border-slate-100">
              <td className="text-left px-1 py-1 font-bold">{y}</td>
              {Array.from({ length: 12 }, (_, i) => {
                const v = monthly[`${y}-${String(i + 1).padStart(2, '0')}`];
                return <td key={i} className={`px-1 ${signClass(v)}`}>{v === undefined ? '' : pct(v, 1)}</td>;
              })}
              <td className={`px-1 ${signClass(yearly[y])}`}>{pct(yearly[y], 1)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
};

const StrategyCard: React.FC<{ s: HomSummary }> = ({ s }) => {
  const r = useResearch().data;
  const c = s.config;
  const p = s.performance;
  const first = r?.summary.first_open ?? s.daily.date[s.daily.vintages_open?.findIndex((v: number) => v > 0) ?? -1];
  const mode = costModeOf(c);
  const lc = c.lifecycle || {};
  const cons = c.construction || {};
  const costs = c.costs || {};
  return (
    <Card title={`${s.strategy_name} 回测摘要`} right={<span className="text-[10px] font-mono text-slate-500">
      {p.start} → {p.end} · final ×{fmt(p.final_nav / c.initial_nav, 3)} · NAV {fmt(p.final_nav, 0)}{first ? ` · first open ${first}` : ''}
    </span>}>
      <p className="text-[11px] text-slate-600 leading-relaxed">
        每 {lc.open_every_n_days ?? 1} 个交易日开一个 Vintage，选 DTE ≥ {lc.min_dte} 的近月，剩余 DTE ≤ {lc.n_roll} 时整体退出
        {c.execution?.lag_days ? `，信号滞后 ${c.execution.lag_days} 日成交` : ''}。
        权重：{WEIGHT_LABEL[s.weights.method] || s.weights.method}（{s.weights.definition}）。
        规模：{lab(SIZING_LABEL, cons.sizing_mode)}。
        {hedgeText(c)}。
        风险限额{c.risk?.enabled === false ? '关闭' : '开启，超限时缩放新开 Vintage'}。
        P&L 按期权与期货逐日盯市并扣除交易成本。
      </p>
      {r?.legs?.length ? (
        <div className="flex flex-wrap gap-2 mt-2">
          {r.legs.map((l) => (
            <span key={l.bucket} title="手数取最近一个 Vintage" className="px-2 py-1 text-[10px] font-bold rounded border bg-white"
              style={{ color: l.sign < 0 ? BRAND.citicRed : BRAND.blue, borderColor: l.sign < 0 ? BRAND.citicRed : BRAND.blue }}>
              {l.product} {l.sign < 0 ? 'Short' : 'Long'} {lab(BUCKET_LABEL, l.bucket)} {l.target}
              {l.lots != null ? ` · ${l.lots > 0 ? '+' : ''}${fmt(l.lots, 0)} lot` : ''}
            </span>
          ))}
          <span data-testid="hom-hedge-chip" title={hedgeText(c)} className="px-2 py-1 text-[10px] font-bold rounded border bg-white border-slate-400 text-slate-600">
            {c.hedge?.enabled === false ? 'Delta 对冲关闭' : `Futures Delta 对冲 · ${c.hedge?.round_lots === false ? '小数手' : `${c.hedge?.lot_unit ?? 1} 手取整`}`}
          </span>
        </div>
      ) : null}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-2 text-[10px] text-slate-500 mt-2">
        <div>Initial capital: ¥{fmt(c.initial_nav / 1e8, 2)} 亿</div>
        <div>成本模式: {costModeText(mode)}</div>
        <div>期权 / 期货手续费: {mode === 'default' ? `${fmt(costs.option_fee_per_lot, 0)} 元/手 / ${(costs.futures_fee_rate * 1e4).toFixed(2)} bp` : '0'}</div>
        <div>执行: {s.execution.mode} · lag {s.execution.lag_days ?? 0}</div>
      </div>
    </Card>
  );
};

export const Overview: React.FC<{ s: HomSummary; history: HomExperimentMeta[]; compare: string[]; onCompare: (v: string[]) => void }> = ({ s, history, compare, onCompare }) => {
  const research = useResearch().data;
  const cmp = useCompare(s.id, compare);
  const [regime, setRegime] = useState('none');
  const p = s.performance;
  const t = s.trading;
  const dd = useMemo(() => {
    const nav0 = s.config.initial_nav;
    let peak = nav0, tpeak = nav0;
    const maps = (compare.length && cmp.data?.items[0]?.id === s.id ? cmp.data.items.slice(1) : []).map((o) => {
      let pk = 1;
      return new Map(o.dates.map((d, i) => { pk = Math.max(pk, o.nav[i]); return [d, o.nav[i] / pk - 1] as [string, number]; }));
    });
    return s.daily.date.map((date: string, i: number) => {
      const n = s.daily.nav[i];
      peak = Math.max(peak, n);
      const r: Row = { date, dd: n / peak - 1 };
      const t = s.theoretical?.daily.nav[i];
      if (t != null) { tpeak = Math.max(tpeak, t); r.tdd = t / tpeak - 1; }
      maps.forEach((m, j) => { r[`c${j}`] = m.get(date) ?? null; });
      return r;
    });
  }, [s, cmp.data, compare.length]);
  const overlays = compare.length && cmp.data?.items[0]?.id === s.id ? cmp.data.items.slice(1) : [];
  const regimes = research?.regime_series || null;
  const regCum = useMemo(() => {
    const f = regimes?.[regime];
    if (!f) return [];
    return cumulate(s.daily.date.map((date: string, i: number) => ({ date, in: f[i] ? s.daily.net_pnl[i] : 0, out: f[i] ? 0 : s.daily.net_pnl[i] })), ['in', 'out']);
  }, [regimes, regime, s]);

  return (
    <div className="space-y-4">
      <StrategyCard s={s} />
      <Card title="收益指标" hint={`${p.start} 至 ${p.end}，${p.n_days} 个交易日 · ${WEIGHT_LABEL[s.weights.method] || s.weights.method} · 成本模式：${costModeText(costModeOf(s.config))}`}>
        <Kpis items={[
          { label: '总收益', value: pct(p.total_return), raw: p.total_return },
          { label: '年化收益', value: pct(p.annualized_return), raw: p.annualized_return },
          { label: '年化波动', value: pct(p.annualized_vol) },
          { label: 'Sharpe', value: fmt(p.sharpe), raw: p.sharpe },
          { label: 'Sortino', value: fmt(p.sortino), raw: p.sortino },
          { label: '最大回撤', value: pct(p.max_drawdown), raw: p.max_drawdown },
          { label: 'Calmar', value: fmt(p.calmar), raw: p.calmar },
          { label: '日胜率', value: pct(p.win_rate, 1) },
          { label: '平均盈利日', value: cny(p.avg_win), raw: p.avg_win },
          { label: '平均亏损日', value: cny(p.avg_loss), raw: p.avg_loss },
          { label: 'Profit Factor', value: fmt(p.profit_factor) },
          { label: '期末 NAV', value: cny(p.final_nav) },
        ]} />
      </Card>

      <Card title="净值曲线 (NAV / initial)" hint={<>
        实线为主曲线净值；虚线为{overlays.length ? ' Compare 叠加的实验' : '理论权重组合'}。点击日期打开当日交易台账。贴边滑条可缩放/平移，设置开始日期后从 1 重新起算。
        {s.theoretical && !overlays.length ? ` 理论组合日收益相关系数 ${fmt(s.theoretical.corr_with_actual)}。` : ''}
      </>}>
        <div className="mb-3 space-y-2">
          <ComparePicker s={s} history={history} value={compare} onChange={onCompare} />
          {regimes && (
            <label className="flex items-center gap-2 text-[10px] font-bold text-slate-500">市场状态着色
              <select aria-label="市场状态着色" className={`${UI.input} px-1 py-0.5`} value={regime} onChange={(e) => setRegime(e.target.value)}>
                <option value="none">无</option>
                {Object.entries(REGIME_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </select>
            </label>
          )}
        </div>
        <NavChart s={s} cmp={cmp.data} active={compare.length > 0} regime={regime} regimes={regimes} />
        {cmp.loading && compare.length > 0 && <p className={UI.subtitle}>加载对比实验…</p>}
        {cmp.err && <p className={`${UI.neg} text-xs`}>{cmp.err}</p>}
        {overlays.length > 0 && cmp.data && <CompareTable c={cmp.data} />}
      </Card>

      <Card title="回撤">
        <Lines data={dd} height={200} yFmt={(v) => pct(v, 1)} testId="hom-drawdown" series={[
          { key: 'dd', label: '回撤', color: BRAND.citicRed },
          ...(overlays.length
            ? overlays.map((o, j) => ({ key: `c${j}`, label: `#${j + 1} ${o.name || o.id}`, dash: true }))
            : s.theoretical ? [{ key: 'tdd', label: '理论组合回撤', color: BRAND.navy40, dash: true }] : []),
        ]} />
      </Card>

      <MetricsPanel />

      <Card title="月度与年度收益"><MonthlyTable monthly={p.monthly_returns || {}} yearly={p.yearly_returns || {}} /></Card>

      <div className="grid xl:grid-cols-2 gap-4">
        <Card title="组合暴露">
          <ExposureTable s={s} keys={['delta', 'futures_dollar_delta', 'net_dollar_delta', 'gamma', 'vega', 'gross_vega', 'theta', 'put_wing_vega', 'call_wing_vega', 'atm_vega', 'put_tail_notional', 'call_tail_notional', 'gross_notional']} />
          <div className="text-[11px] mt-2 text-slate-600">
            最差单日损失 <b className={signClass(s.exposure.max_loss)}>{cny(s.exposure.max_loss)}</b> · 最差压力损失{' '}
            <b className={signClass(-s.risk.max_stress_loss)}>{cny(-s.risk.max_stress_loss)}</b>
          </div>
        </Card>
        <Card title="交易质量" right={<Tag strong={t.spread_status === 'estimated'}>价差{t.spread_status === 'estimated' ? '为估算' : '取自 bid/ask'}</Tag>}>
          <Kpis items={[
            { label: '平均价差（点）', value: fmt(t.avg_spread_pts), note: `${cny(t.avg_spread_cny_per_lot)} 元/手` },
            { label: '平均滑点（点）', value: fmt(t.avg_slippage_pts), note: `${cny(t.avg_slippage_cny_per_lot)} 元/手` },
            { label: '年化换手（×NAV）', value: fmt(t.annual_turnover, 1), note: `日均 ${pct(t.avg_daily_turnover, 1)}` },
            { label: '日均成本', value: cny(t.avg_daily_cost) },
            { label: '平均持有期（日）', value: fmt(t.avg_holding_days, 1) },
            { label: '入场平均 DTE', value: fmt(t.avg_entry_dte, 1) },
            { label: '退出平均 DTE', value: fmt(t.avg_exit_dte, 1) },
            { label: '平均存续 Vintage', value: fmt(t.avg_live_vintages, 1) },
            { label: '平均期权合约数', value: fmt(t.avg_option_contracts, 1) },
            { label: 'Vintage 总数', value: fmt(t.n_vintages, 0), note: `胜率 ${pct(t.vintage_win_rate, 1)}` },
            { label: 'OI 使用率', value: pct(t.avg_oi_usage), note: '平均单合约占持仓量' },
            { label: '成交量使用率', value: pct(t.avg_volume_usage), note: `最高 ${pct(t.max_volume_usage, 1)}` },
            { label: '期权成交手数', value: fmt(t.option_lots_traded, 0) },
            { label: '期货成交手数', value: fmt(t.futures_lots_traded, 0), note: `换月 ${t.hedge_rolls ?? 0} 次` },
            { label: '平均风控缩放', value: fmt(t.avg_risk_scale, 3) },
            { label: '平均入场矩暴露', value: cny(t.avg_entry_moment_exposure) },
          ]} />
        </Card>
      </div>

      <Card title="市场状态表现" hint={`持续状态用前一交易日及以前的数据划分；大幅涨跌按当日收益相对此前波动率是否超过 2 倍标准差判定。${regimes ? '点击某个状态，在净值曲线和累计 P&L 中查看该状态。' : ''}`}>
        <Table data={s.regimes} onRow={regimes ? (r) => setRegime(regime === r.regime ? 'none' : r.regime) : undefined} active={(r) => r.regime === regime} cols={[
          { key: 'regime', label: '状态', left: true, f: (v) => lab(REGIME_LABEL, v) },
          { key: 'days', label: '天数' },
          { key: 'total_pnl', label: '总 P&L', f: cny, sign: true },
          { key: 'avg_daily_pnl', label: '日均 P&L', f: cny, sign: true },
          { key: 'annualized_return', label: '年化收益', f: (v) => pct(v, 1), sign: true },
          { key: 'annualized_vol', label: '年化波动', f: (v) => pct(v, 1) },
          { key: 'sharpe', label: 'Sharpe', f: (v) => fmt(v), sign: true },
          { key: 'win_rate', label: '胜率', f: (v) => pct(v, 1) },
          { key: 'worst_day_pnl', label: '最差日', f: cny, sign: true },
        ]} />
        {regCum.length > 0 && (
          <div className="mt-3"><Lines data={regCum} recalc="zero" series={[
            { key: 'in', label: `${REGIME_LABEL[regime]}期间累计 P&L` },
            { key: 'out', label: '其余交易日累计 P&L', color: BRAND.navy40, dash: true },
          ]} /></div>
        )}
      </Card>

      <Card title="持仓盈亏台账" hint="点击合约展开当日成交。全周期视图按合约汇总整个回测。">
        <LedgerPanel s={s} greeks={false} />
      </Card>
    </div>
  );
};
