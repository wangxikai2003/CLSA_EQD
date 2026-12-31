import React, { useEffect, useMemo, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  fetchQisBacktest,
  QisBacktestResponse,
  QisVolRvParams,
} from '../../services/api_v1';
import { QIS } from './qisTheme';

type MonthRow = {
  month: string;
  legacy: number;
  filteredOpen: number;
  skipped: number;
};

function monthKey(d: string): string {
  return String(d || '').slice(0, 7);
}

function openDatesFromDaily(payload: QisBacktestResponse | null): Set<string> {
  const out = new Set<string>();
  const daily = payload?.call_skew_open_daily;
  if (!daily?.dates?.length || !daily.opened?.length) return out;
  daily.dates.forEach((d, i) => {
    if (Number(daily.opened[i]) > 0) out.add(String(d).slice(0, 10));
  });
  return out;
}

function spreadByDate(payload: QisBacktestResponse | null): Map<string, number> {
  const out = new Map<string, number>();
  const daily = payload?.call_skew_open_daily;
  (daily?.dates ?? []).forEach((d, i) => {
    const v = daily?.spread?.[i];
    if (v != null && Number.isFinite(Number(v))) out.set(String(d).slice(0, 10), Number(v));
  });
  return out;
}

function mean(xs: number[]): number | null {
  if (!xs.length) return null;
  return xs.reduce((a, b) => a + b, 0) / xs.length;
}

export default function QisCallSkewOpenStats({
  filtered,
  fetchParams,
}: {
  filtered: QisBacktestResponse;
  fetchParams: QisVolRvParams;
}) {
  const [legacy, setLegacy] = useState<QisBacktestResponse | null>(null);
  const [status, setStatus] = useState('正在读取无过滤老版本开仓…');

  useEffect(() => {
    const ac = new AbortController();
    setLegacy(null);
    setStatus('正在读取无过滤老版本开仓…');
    fetchQisBacktest(
      'qis_call_skew',
      false,
      { signal: ac.signal },
      252,
      '3M-6M',
      'both',
      'iv',
      'quantile',
      false,
      0.1,
      0.9,
      {
        ...fetchParams,
        vega_hedge_open: false,
        iv_spread_filter_enabled: false,
        include_call_skew_open_daily: true,
        ablation: true,
      },
    )
      .then((payload) => {
        if (ac.signal.aborted) return;
        setLegacy(payload);
        setStatus('');
      })
      .catch((e) => {
        if ((e as Error)?.name === 'AbortError' || ac.signal.aborted) return;
        setStatus(`老版本开仓读取失败：${((e as Error)?.message || String(e)).slice(0, 120)}`);
      });
    return () => ac.abort();
  }, [
    fetchParams.universe,
    fetchParams.target_otm_delta,
    fetchParams.long_delta_threshold,
    fetchParams.hedger_mode,
    fetchParams.option_fee_pct,
    fetchParams.option_slippage_pct,
    fetchParams.futures_fee_pct,
    fetchParams.futures_slippage_pct,
    fetchParams.fix_tc,
    fetchParams.use_vol_bump_tc,
  ]);

  const daily = filtered.call_skew_open_daily;
  const months = useMemo(() => {
    if (!daily?.dates?.length) return [] as MonthRow[];
    const legacyDates = openDatesFromDaily(legacy);
    const filteredDates = new Set(daily.dates.map((d) => String(d).slice(0, 10)));
    const allDates = new Set<string>([...filteredDates, ...legacyDates]);
    const openedByDate = new Map<string, number>();
    const skippedByDate = new Map<string, number>();
    daily.dates.forEach((raw, i) => {
      const d = String(raw).slice(0, 10);
      openedByDate.set(d, Number(daily.opened[i]) > 0 ? 1 : 0);
      skippedByDate.set(d, Number(daily.filtered?.[i]) > 0 ? 1 : 0);
    });
    const byMonth = new Map<string, MonthRow>();
    Array.from(allDates)
      .sort()
      .forEach((d) => {
        const key = monthKey(d);
        const row = byMonth.get(key) ?? { month: key, legacy: 0, filteredOpen: 0, skipped: 0 };
        if (legacyDates.has(d)) row.legacy += 1;
        row.filteredOpen += openedByDate.get(d) ?? 0;
        row.skipped += skippedByDate.get(d) ?? 0;
        byMonth.set(key, row);
      });
    return Array.from(byMonth.values());
  }, [daily, legacy]);

  const totals = useMemo(() => {
    const legacyN = months.reduce((s, r) => s + r.legacy, 0);
    const openN = months.reduce((s, r) => s + r.filteredOpen, 0);
    const skipN = months.reduce((s, r) => s + r.skipped, 0);
    const newSpreads: number[] = [];
    const oldSpreads: number[] = [];
    const legacyDates = openDatesFromDaily(legacy);
    const legacySpread = spreadByDate(legacy);
    legacyDates.forEach((d) => {
      const v = legacySpread.get(d);
      if (v != null) oldSpreads.push(v);
    });
    const newSpread = spreadByDate(filtered);
    (daily?.dates ?? []).forEach((d, i) => {
      if (Number(daily?.opened?.[i]) > 0) {
        const v = newSpread.get(String(d).slice(0, 10));
        if (v != null) newSpreads.push(v);
      }
    });
    return {
      planned: legacyN,
      legacyN,
      openN,
      skipN,
      ratio: legacyN > 0 ? skipN / legacyN : null,
      oldSpread: mean(oldSpreads),
      newSpread: mean(newSpreads),
    };
  }, [months, legacy, daily, filtered]);

  const years = useMemo(() => {
    const byYear = new Map<string, { year: string; legacy: number; opened: number; skipped: number }>();
    for (const row of months) {
      const year = row.month.slice(0, 4);
      const cur = byYear.get(year) ?? { year, legacy: 0, opened: 0, skipped: 0 };
      cur.legacy += row.legacy;
      cur.opened += row.filteredOpen;
      cur.skipped += row.skipped;
      byYear.set(year, cur);
    }
    return Array.from(byYear.values());
  }, [months]);

  const threshold = Number(filtered.params?.iv_spread_max ?? daily?.iv_spread_max ?? 0);

  if (!daily?.dates?.length) {
    return (
      <div data-call-skew-open-stats="missing" className="bg-white rounded-lg border border-slate-200 p-4 shadow-sm">
        <h3 className="font-bold text-[#000066] text-sm mb-1">开仓统计</h3>
        <p className="text-[11px] text-slate-400">当前结果没有引擎逐日开仓标记，无法汇总过滤前后的开仓。</p>
      </div>
    );
  }

  const legacyReady = Boolean(legacy?.call_skew_open_daily?.dates?.length);

  return (
    <div data-call-skew-open-stats="ready" className="bg-white rounded-lg border border-slate-200 p-4 shadow-sm space-y-3">
      <div className="flex flex-wrap items-baseline gap-2">
        <h3 className="font-bold text-[#000066] text-sm">开仓统计</h3>
        <span className="text-[10px] text-slate-400">
          固定模式 · 阈值 {threshold.toFixed(4)}（绝对 IV 差）· 按月汇总开仓次数。日度开仓为 0/1，图中不按日画柱。
          老版本开仓来自同参数无过滤回测的逐日开仓标记；新版本开仓和过滤来自引擎逐日标记。
        </span>
      </div>
      {status && <p className="text-[10px] text-slate-500 font-mono">{status}</p>}
      <div className="grid grid-cols-1 lg:grid-cols-5 gap-4">
        <div className="lg:col-span-3 h-[280px]">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={months}>
              <CartesianGrid strokeDasharray="3 3" stroke={QIS.grid} />
              <XAxis dataKey="month" tick={{ fontSize: 9 }} minTickGap={24} />
              <YAxis tick={{ fontSize: 10 }} allowDecimals={false} width={36} />
              <Tooltip contentStyle={{ fontSize: 11 }} />
              <Legend wrapperStyle={{ fontSize: 10 }} />
              <Bar dataKey="legacy" name="老版本开仓" fill={QIS.navy} isAnimationActive={false} />
              <Bar dataKey="filteredOpen" name="新版本开仓" fill={QIS.blue} isAnimationActive={false} />
              <Bar dataKey="skipped" name="被过滤" fill={QIS.red} isAnimationActive={false} />
            </BarChart>
          </ResponsiveContainer>
        </div>
        <div className="lg:col-span-2 overflow-x-auto">
          <table className="w-full text-xs">
            <tbody>
              <tr className="border-b border-slate-100">
                <td className="py-1.5 pr-2 text-slate-500">计划开仓日数</td>
                <td data-stat="planned" className="py-1.5 tabular-nums font-bold text-[#000066]">{legacyReady ? totals.planned : '—'}</td>
              </tr>
              <tr className="border-b border-slate-100">
                <td className="py-1.5 pr-2 text-slate-500">老版本开仓次数</td>
                <td data-stat="legacy" className="py-1.5 tabular-nums font-bold text-[#000066]">{legacyReady ? totals.legacyN : '—'}</td>
              </tr>
              <tr className="border-b border-slate-100">
                <td className="py-1.5 pr-2 text-slate-500">新版本开仓次数</td>
                <td data-stat="opened" className="py-1.5 tabular-nums font-bold text-[#000066]">{totals.openN}</td>
              </tr>
              <tr className="border-b border-slate-100">
                <td className="py-1.5 pr-2 text-slate-500">被过滤掉的开仓次数</td>
                <td data-stat="skipped" className="py-1.5 tabular-nums font-bold text-[#000066]">{totals.skipN}</td>
              </tr>
              <tr className="border-b border-slate-100">
                <td className="py-1.5 pr-2 text-slate-500">过滤比例</td>
                <td data-stat="ratio" className="py-1.5 tabular-nums font-bold text-[#000066]">
                  {legacyReady && totals.ratio != null ? `${(totals.ratio * 100).toFixed(1)}%` : '—'}
                </td>
              </tr>
              <tr className="border-b border-slate-100">
                <td className="py-1.5 pr-2 text-slate-500">老版本开仓日平均 ATM−OTM</td>
                <td className="py-1.5 tabular-nums text-[#000066]">
                  {totals.oldSpread == null ? '—' : totals.oldSpread.toFixed(4)}
                </td>
              </tr>
              <tr className="border-b border-slate-100">
                <td className="py-1.5 pr-2 text-slate-500">新版本开仓日平均 ATM−OTM</td>
                <td className="py-1.5 tabular-nums text-[#000066]">
                  {totals.newSpread == null ? '—' : totals.newSpread.toFixed(4)}
                </td>
              </tr>
            </tbody>
          </table>
          <p className="text-[9px] text-slate-400 mt-2">
            计划开仓日数按老版本实际开仓日计。过滤比例 = 被过滤次数 / 老版本开仓次数。月度柱高之和等于上表次数。
          </p>
        </div>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="text-left text-slate-500 border-b border-slate-200">
              <th className="py-1.5 pr-3 font-bold">年份</th>
              <th className="py-1.5 pr-3 font-bold">老版本开仓</th>
              <th className="py-1.5 pr-3 font-bold">新版本开仓</th>
              <th className="py-1.5 font-bold">过滤次数</th>
            </tr>
          </thead>
          <tbody>
            {years.map((y) => (
              <tr key={y.year} className="border-b border-slate-100 text-[#000066]">
                <td className="py-1.5 pr-3 font-bold">{y.year}</td>
                <td className="py-1.5 pr-3 tabular-nums">{legacyReady ? y.legacy : '—'}</td>
                <td className="py-1.5 pr-3 tabular-nums">{y.opened}</td>
                <td className="py-1.5 tabular-nums">{y.skipped}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="overflow-x-auto max-h-48">
        <table className="w-full text-xs">
          <thead>
            <tr className="text-left text-slate-500 border-b border-slate-200">
              <th className="py-1.5 pr-3 font-bold">月份</th>
              <th className="py-1.5 pr-3 font-bold">老版本开仓</th>
              <th className="py-1.5 pr-3 font-bold">新版本开仓</th>
              <th className="py-1.5 font-bold">过滤次数</th>
            </tr>
          </thead>
          <tbody>
            {months.map((m) => (
              <tr key={m.month} className="border-b border-slate-100 text-[#000066]">
                <td className="py-1 pr-3 font-mono">{m.month}</td>
                <td className="py-1 pr-3 tabular-nums">{legacyReady ? m.legacy : '—'}</td>
                <td className="py-1 pr-3 tabular-nums">{m.filteredOpen}</td>
                <td className="py-1 tabular-nums">{m.skipped}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
