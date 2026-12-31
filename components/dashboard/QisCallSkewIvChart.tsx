import React, { useMemo } from 'react';
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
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
    const skip = history?.call_skew_iv_filter_skip;
    if (!dates.length || !atm?.length || !otm?.length || !spread?.length) return [];
    return dates.map((d, i) => ({
      d: String(d).slice(0, 10),
      atm: toPct(atm[i]),
      otm: toPct(otm[i]),
      spread: toPct(spread[i]),
      median: toPct(median?.[i]),
      filtered: skip?.[i] ? toPct(spread[i]) : null,
    })) as Record<string, unknown>[];
  }, [history]);

  const delta = history?.call_skew_iv_meta?.target_otm_delta;
  const window = history?.call_skew_iv_meta?.spread_median_window ?? 252;
  const filterOn = Boolean(history?.call_skew_iv_meta?.iv_spread_filter_enabled);
  const threshold = history?.call_skew_iv_meta?.iv_spread_max;
  const thresholdPct =
    filterOn && threshold != null && Number.isFinite(Number(threshold))
      ? Number(threshold) * 100
      : null;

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
          {filterOn && thresholdPct != null
            ? `；虚线为开仓阈值 ${thresholdPct.toFixed(2)}%，点为引擎记录的过滤日`
            : ''}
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
                stroke={QIS.goldStroke}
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
                stroke={QIS.ink}
                dot={false}
                strokeWidth={1.3}
                strokeDasharray="4 3"
                connectNulls
                isAnimationActive={false}
              />
              {thresholdPct != null && (
                <ReferenceLine
                  yAxisId="spread"
                  y={thresholdPct}
                  stroke={QIS.ink}
                  strokeDasharray="5 3"
                  label={{ value: '阈值', fontSize: 10, fill: QIS.ink }}
                />
              )}
              {filterOn && (
                <Line
                  yAxisId="spread"
                  type="monotone"
                  dataKey="filtered"
                  name="过滤日"
                  stroke={QIS.gold}
                  strokeWidth={0}
                  dot={{ r: 2.5, fill: QIS.gold, strokeWidth: 0 }}
                  connectNulls={false}
                  isAnimationActive={false}
                />
              )}
            </LineChart>
          </ResponsiveContainer>
        )}
      </ChartZoomFrame>
    </div>
  );
}
