import React, { useMemo } from 'react';
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { QisVolRvIvHistory } from '../../services/api_v1';
import ChartZoomFrame from './ChartZoomFrame';
import { QIS } from './qisTheme';

function toPct(v: number | null | undefined): number | null {
  if (v == null || !Number.isFinite(Number(v))) return null;
  return Number(v) * 100;
}

export default function QisCallSkewIvChart({
  history,
}: {
  history?: QisVolRvIvHistory | null;
}) {
  const chartData = useMemo(() => {
    const dates = history?.dates ?? [];
    const atm = history?.call_skew_atm_iv;
    const otm = history?.call_skew_otm_iv;
    const spread = history?.call_skew_iv_spread;
    const median = history?.call_skew_iv_spread_median;
    if (!dates.length || !atm?.length || !otm?.length || !spread?.length) return [];
    return dates.map((d, i) => ({
      d: String(d).slice(0, 10),
      atm: toPct(atm[i]),
      otm: toPct(otm[i]),
      spread: toPct(spread[i]),
      median: toPct(median?.[i]),
    })) as Record<string, unknown>[];
  }, [history]);

  const delta = history?.call_skew_iv_meta?.target_otm_delta;
  const window = history?.call_skew_iv_meta?.spread_median_window ?? 252;

  if (!chartData.length) {
    return (
      <div className="bg-white rounded-lg border border-slate-200 p-4 shadow-sm">
        <h3 className="font-bold text-[#000066] text-sm mb-1">ATM / OTM IV</h3>
        <p className="text-[11px] text-slate-400">暂无 Call Skew 的 ATM、OTM IV 序列。</p>
      </div>
    );
  }

  return (
    <div className="bg-white rounded-lg border border-slate-200 p-4 shadow-sm">
      <div className="flex flex-wrap items-baseline gap-2 mb-2">
        <h3 className="font-bold text-[#000066] text-sm">ATM / OTM IV</h3>
        <span className="text-[10px] text-slate-400">
          近月 ATM call 与目标 {delta != null ? `${Math.round(Number(delta) * 100)}Δ` : 'OTM'} call
          的反解 IV；右轴为 ATM(IV) − OTM(IV) 及其过去 {window} 日中位数
        </span>
      </div>
      <ChartZoomFrame
        data={chartData}
        yKeys={['atm', 'otm']}
        recalcMode="none"
        height={280}
      >
        {(win) => (
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={win.data}>
              <CartesianGrid strokeDasharray="3 3" stroke={QIS.grid} />
              <XAxis dataKey="d" tick={{ fontSize: 9 }} minTickGap={40} />
              <YAxis
                yAxisId="iv"
                tick={{ fontSize: 10 }}
                tickFormatter={(v: number) => `${Number(v).toFixed(1)}%`}
                domain={win.yDomain ?? ['auto', 'auto']}
                allowDataOverflow={!!win.yDomain}
                width={48}
              />
              <YAxis
                yAxisId="spread"
                orientation="right"
                tick={{ fontSize: 10 }}
                tickFormatter={(v: number) => `${Number(v).toFixed(1)}%`}
                domain={['auto', 'auto']}
                width={48}
              />
              <Tooltip
                contentStyle={{ fontSize: 11 }}
                formatter={(v: number, name: string) =>
                  v == null || !Number.isFinite(Number(v))
                    ? ['—', name]
                    : [`${Number(v).toFixed(2)}%`, name]
                }
              />
              <Legend wrapperStyle={{ fontSize: 10 }} />
              <Line
                yAxisId="iv"
                type="monotone"
                dataKey="atm"
                name="ATM IV"
                stroke={QIS.navy}
                dot={false}
                strokeWidth={1.6}
                connectNulls
                isAnimationActive={false}
              />
              <Line
                yAxisId="iv"
                type="monotone"
                dataKey="otm"
                name="OTM IV"
                stroke={QIS.gold}
                dot={false}
                strokeWidth={1.6}
                connectNulls
                isAnimationActive={false}
              />
              <Line
                yAxisId="spread"
                type="monotone"
                dataKey="spread"
                name="ATM−OTM"
                stroke={QIS.red}
                dot={false}
                strokeWidth={1.4}
                connectNulls
                isAnimationActive={false}
              />
              <Line
                yAxisId="spread"
                type="monotone"
                dataKey="median"
                name={`${window}日中位数`}
                stroke={QIS.slate}
                dot={false}
                strokeWidth={1.3}
                strokeDasharray="4 3"
                connectNulls
                isAnimationActive={false}
              />
            </LineChart>
          </ResponsiveContainer>
        )}
      </ChartZoomFrame>
    </div>
  );
}
