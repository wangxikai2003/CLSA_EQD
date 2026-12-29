import React, { useMemo } from 'react';
import type { HomSummary } from '../../../services/api_v1/homResearch';
import { BRAND } from '../../../utils/brand';
import { Replication, VolSeries } from './Research';
import { Card, fmt, Kpis, Lines, pct, rows, Tag } from './ui';

const two = (v: any) => fmt(v, 2);
const sci = (v: any) => (typeof v === 'number' ? v.toExponential(1) : '—');

export const MarketView: React.FC<{ s: HomSummary }> = ({ s }) => {
  const skew = s.weights.order === 3;
  const ref = useMemo(() => rows(s.reference), [s]);
  const mom = useMemo(() => rows(s.daily, ['moment_exposure', 'spot']), [s]);
  const lastRef = ref[ref.length - 1] || {};
  return (
    <div className="space-y-4">
      <VolSeries />
      <Replication s={s} />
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
          <Lines data={mom} height={210} rFmt={(v) => fmt(v, 0)} series={[
            { key: 'moment_exposure', label: `持仓${skew ? '三' : '四'}阶矩暴露（元）` },
            { key: 'spot', label: '标的指数（右轴）', color: BRAND.muted, right: true, dash: true },
          ]} />
          <Lines data={ref} height={210} yFmt={two} series={[
            { key: 'coverage_lo', label: '条带下沿（σ）', color: BRAND.citicRed }, { key: 'coverage_hi', label: '条带上沿（σ）' },
          ]} />
        </div>
      </Card>
    </div>
  );
};
