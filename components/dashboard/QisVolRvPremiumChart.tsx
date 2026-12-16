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
import { QisVolRvPremiumHistory } from '../../services/api_v1';
import ChartZoomFrame from './ChartZoomFrame';

function toPct(v: number | null | undefined): number | null {
  if (v == null || !Number.isFinite(Number(v))) return null;
  return Number(v) * 100;
}

export default function QisVolRvPremiumChart({
  history,
}: {
  history?: QisVolRvPremiumHistory | null;
}) {
  const mode = history?.meta?.chart_mode || 'ratio';
  const book = history?.meta?.book_mode;
  const structure = history?.meta?.short_structure;
  const strikeMode = history?.meta?.short_strike_mode;

  const chartData = useMemo(() => {
    if (!history?.dates?.length) return [];
    const n = history.dates.length;
    const rows: Record<string, string | number | null>[] = [];
    for (let i = 0; i < n; i += 1) {
      const row: Record<string, string | number | null> = {
        d: String(history.dates[i]).slice(0, 10),
      };
      if (mode === 'ratio') {
        const r = history.premium_ratio?.[i];
        row['Premium receive/pay'] =
          r == null || !Number.isFinite(Number(r)) ? null : Number(r);
      } else if (mode === 'pay_only') {
        row.Premium = toPct(history.premium_pay?.[i]);
      } else {
        row.Premium = toPct(history.premium_receive?.[i]);
      }
      rows.push(row);
    }
    return rows;
  }, [history, mode]);

  const yKeys = useMemo(() => {
    if (mode === 'ratio') return ['Premium receive/pay'];
    return ['Premium'];
  }, [mode]);

  if (!history?.dates?.length) {
    return (
      <div className="bg-white rounded-lg border border-slate-200 p-4">
        <h3 className="font-bold text-[#000066] text-sm mb-1">权利金 Premium</h3>
        <p className="text-[11px] text-slate-400">
          暂无 premium 历史（需刷新回测以写入 premium_history）。
        </p>
      </div>
    );
  }

  const title =
    mode === 'receive_only'
      ? 'Premium（卖出收取）'
      : mode === 'pay_only'
        ? 'Premium（买入支付）'
        : 'Premium receive / pay';

  const shortLabel =
    strikeMode === 'otm4'
      ? 'OTM4 calls'
      : structure || 'ATM';
  const hint =
    mode === 'receive_only'
      ? `short_only · ${shortLabel} 开仓单位权利金 / F`
      : mode === 'pay_only'
        ? 'long_only · 远端 OTM 开仓单位权利金 / F'
        : `both · ${strikeMode === 'otm4' ? 'OTM4 ' : ''}短腿收取 / 长腿支付（receive÷pay）`;

  const isRatio = mode === 'ratio';

  return (
    <div className="bg-white rounded-lg border border-slate-200 p-4">
      <div className="flex flex-wrap items-center gap-2 mb-2">
        <h3 className="font-bold text-[#000066] text-sm">{title}</h3>
        <span className="text-[10px] text-slate-400">
          {hint}
          {book ? ` · book=${book}` : ''}
        </span>
      </div>
      <ChartZoomFrame data={chartData} yKeys={yKeys} recalcMode="none" height={280}>
        {(win) => (
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={win.data}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis dataKey="d" tick={{ fontSize: 9 }} minTickGap={40} />
              <YAxis
                tick={{ fontSize: 10 }}
                tickFormatter={(v: number) =>
                  isRatio ? Number(v).toFixed(2) : `${Number(v).toFixed(2)}%`
                }
                domain={win.yDomain ?? ['auto', 'auto']}
                allowDataOverflow={!!win.yDomain}
                width={48}
              />
              <Tooltip
                contentStyle={{ fontSize: 11 }}
                formatter={(v: number) =>
                  v == null || !Number.isFinite(v)
                    ? '—'
                    : isRatio
                      ? Number(v).toFixed(3)
                      : `${Number(v).toFixed(3)}%`
                }
              />
              <Legend wrapperStyle={{ fontSize: 10 }} />
              {isRatio ? (
                <Line
                  type="monotone"
                  dataKey="Premium receive/pay"
                  name="receive / pay"
                  stroke="#0369a1"
                  strokeWidth={1.5}
                  dot={false}
                  connectNulls
                  isAnimationActive={false}
                />
              ) : (
                <Line
                  type="monotone"
                  dataKey="Premium"
                  name="Premium"
                  stroke={mode === 'pay_only' ? '#C2410C' : '#0F766E'}
                  strokeWidth={1.5}
                  dot={false}
                  connectNulls
                  isAnimationActive={false}
                />
              )}
            </LineChart>
          </ResponsiveContainer>
        )}
      </ChartZoomFrame>
      <p className="text-[9px] text-slate-400 mt-1">
        {isRatio
          ? '纵轴为开仓日 premium_receive ÷ premium_pay（无量纲）。无开仓或缺腿为空点。'
          : '纵轴为开仓日单位权利金 / forward（%）。无开仓日为空点。'}
      </p>
    </div>
  );
}
