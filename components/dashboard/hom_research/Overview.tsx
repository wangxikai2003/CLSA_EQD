import React, { useMemo } from 'react';
import type { HomSummary } from '../../../services/api_v1/homResearch';
import { BRAND } from '../../../utils/brand';
import { costModeOf, costModeText, EXPOSURE_LABELS, lab, REGIME_LABEL, WEIGHT_LABEL } from './labels';
import { Card, cny, fmt, Kpis, Lines, pct, rows, signClass, Table, Tag } from './ui';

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

export const Overview: React.FC<{ s: HomSummary }> = ({ s }) => {
  const p = s.performance;
  const t = s.trading;
  const skew = s.weights.order === 3;
  const nav = useMemo(() => {
    const d = rows(s.daily, ['nav']);
    let peak = s.config.initial_nav;
    return d.map((r, i) => {
      peak = Math.max(peak, r.nav);
      return { ...r, theo: s.theoretical?.daily.nav[i], dd: r.nav / peak - 1 };
    });
  }, [s]);
  const ref = useMemo(() => rows(s.reference), [s]);
  const mom = useMemo(() => rows(s.daily, ['moment_exposure']), [s]);
  const lastRef = ref[ref.length - 1] || {};

  return (
    <div className="space-y-4">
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

      <div className="grid xl:grid-cols-3 gap-4">
        <Card className="xl:col-span-2" title="净值（元）" hint={s.theoretical ? `理论组合使用同一生命周期、对冲与成本，日收益相关系数 ${fmt(s.theoretical.corr_with_actual)}` : undefined}>
          <Lines data={nav} zero={false} height={270} series={[
            { key: 'nav', label: '实际交易组合' },
            ...(s.theoretical ? [{ key: 'theo', label: '理论权重组合', color: BRAND.navy40, dash: true }] : []),
          ]} />
        </Card>
        <Card title="回撤">
          <Lines data={nav} height={270} yFmt={(v) => pct(v, 1)} series={[{ key: 'dd', label: '回撤', color: BRAND.citicRed }]} />
        </Card>
      </div>

      <Card title="月度与年度收益"><MonthlyTable monthly={p.monthly_returns || {}} yearly={p.yearly_returns || {}} /></Card>

      <div className="grid xl:grid-cols-2 gap-4">
        <Card title="组合暴露">
          <ExposureTable s={s} keys={['delta', 'net_dollar_delta', 'gamma', 'vega', 'gross_vega', 'theta', 'put_wing_vega', 'call_wing_vega', 'atm_vega', 'put_tail_notional', 'call_tail_notional', 'gross_notional']} />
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

      <Card title="市场状态表现" hint="持续状态用前一交易日及以前的数据划分；大幅涨跌按当日收益相对此前波动率是否超过 2 倍标准差判定。">
        <Table data={s.regimes} cols={[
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
      </Card>

      <Card title="理论矩参考序列" right={<Tag>仅供研究参考</Tag>}
        hint="IVar 为 OTM 期权条带的日度模型无关隐含方差；M3 = r³/IVar^1.5，M4 = r⁴/IVar²，IVar 取前一日。这些序列不计入实际 P&L。">
        <Kpis items={[
          { label: 'IVar（日度）', value: sci(lastRef.ivar_daily) },
          { label: 'ATM IV', value: pct(lastRef.atm_iv, 1) },
          { label: '隐含 Skew', value: two(lastRef.implied_skew) },
          { label: '隐含 Kurt', value: two(lastRef.implied_kurt) },
          { label: '统计偏度 60D', value: two(lastRef.stat_skew_60d) },
          { label: '统计峰度 60D', value: two(lastRef.stat_kurt_60d) },
        ]} />
        <div className="grid xl:grid-cols-2 gap-3 mt-3">
          <Lines data={ref} yFmt={two} height={210} series={skew
            ? [{ key: 'implied_skew', label: '隐含 Skew' }, { key: 'stat_skew_60d', label: '统计偏度 60D', color: BRAND.citicRed }, { key: 'm3_20d', label: 'M3 20D 均值' }]
            : [{ key: 'implied_kurt', label: '隐含 Kurt' }, { key: 'stat_kurt_60d', label: '统计峰度 60D', color: BRAND.citicRed }, { key: 'm4_20d', label: 'M4 20D 均值' }]} />
          <Lines data={ref} yFmt={(v) => pct(v, 1)} height={210} series={[
            { key: 'risk_reversal', label: '25Δ Risk Reversal (C-P)' },
            { key: 'put25_minus_atm', label: 'Put25 - ATM', color: BRAND.citicRed },
            { key: 'call25_minus_atm', label: 'Call25 - ATM', color: BRAND.navy40 },
          ]} />
          <Lines data={ref} yFmt={sci} height={210} zero={false} series={[{ key: 'ivar_daily', label: 'IVar（日度）' }]} />
          <Lines data={ref} height={210} yFmt={two} series={skew
            ? [{ key: 'm3', label: 'M3' }, { key: 'm4', label: 'M4', color: BRAND.navy40 }]
            : [{ key: 'm4', label: 'M4' }, { key: 'm3', label: 'M3', color: BRAND.navy40 }]} />
          <Lines data={ref} height={210} yFmt={(v) => fmt(v, 0)} series={[{ key: 'theoretical_swap_pnl', label: '理论矩互换累计单位收益' }]} />
          <Lines data={mom} height={210} series={[{ key: 'moment_exposure', label: `持仓${skew ? '三' : '四'}阶矩暴露（元）` }]} />
        </div>
      </Card>
    </div>
  );
};
