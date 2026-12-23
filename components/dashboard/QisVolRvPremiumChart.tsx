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
import { QIS } from './qisTheme';

function toPct(v: number | null | undefined): number | null {
  if (v == null || !Number.isFinite(Number(v))) return null;
  return Number(v) * 100;
}

function finiteOrNull(v: number | null | undefined): number | null {
  if (v == null || !Number.isFinite(Number(v))) return null;
  return Number(v);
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
    const unitRecv = history.unit_receive ?? history.premium_receive;
    const unitPay = history.unit_pay ?? history.premium_pay;
    const unitRatio = history.unit_ratio ?? history.premium_ratio;
    const rows: Record<string, string | number | null>[] = [];
    for (let i = 0; i < n; i += 1) {
      const row: Record<string, string | number | null> = {
        d: String(history.dates[i]).slice(0, 10),
      };
      if (mode === 'ratio') {
        row['Unit receive/pay'] = finiteOrNull(unitRatio?.[i]);
        row['Cashflow receive/pay'] = finiteOrNull(history.cashflow_ratio?.[i]);
      } else if (mode === 'pay_only') {
        row.Premium = toPct(unitPay?.[i]);
      } else {
        // receive_only: prefer actual short unit when present (OTM4 real mid/F).
        const actual = history.actual_short_unit?.[i];
        const unit = unitRecv?.[i];
        row.Premium = toPct(actual != null ? actual : unit);
        if (actual != null && unit != null) {
          row['Unit (prem_ref)'] = toPct(unit);
        }
      }
      rows.push(row);
    }
    return rows;
  }, [history, mode]);

  const yKeys = useMemo(() => {
    if (mode === 'ratio') return ['Cashflow receive/pay', 'Unit receive/pay'];
    if (mode === 'receive_only' && chartData.some((r) => r['Unit (prem_ref)'] != null)) {
      return ['Premium', 'Unit (prem_ref)'];
    }
    return ['Premium'];
  }, [mode, chartData]);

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
        : 'Premium cashflow / unit ratio';

  const shortLabel =
    strikeMode === 'otm4'
      ? 'OTM4 calls'
      : structure || 'ATM';
  const hint =
    mode === 'receive_only'
      ? `short_only · ${shortLabel} 开仓单位权利金 / F`
      : mode === 'pay_only'
        ? 'long_only · 远端 OTM 开仓单位权利金 / F'
        : `both · ${strikeMode === 'otm4' ? 'OTM4 ' : ''}cashflow=Σ|n|·mid（含 L）· unit=mid/F（不含 L）`;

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
                <>
                  <Line
                    type="monotone"
                    dataKey="Cashflow receive/pay"
                    name="cashflow ratio"
                    stroke={QIS.navy}
                    strokeWidth={1.5}
                    dot={false}
                    connectNulls
                    isAnimationActive={false}
                  />
                  <Line
                    type="monotone"
                    dataKey="Unit receive/pay"
                    name="unit ratio"
                    stroke="#94a3b8"
                    strokeWidth={1.2}
                    strokeDasharray="4 3"
                    dot={false}
                    connectNulls
                    isAnimationActive={false}
                  />
                </>
              ) : (
                <>
                  <Line
                    type="monotone"
                    dataKey="Premium"
                    name={mode === 'receive_only' ? 'actual / F' : 'Premium'}
                    stroke={mode === 'pay_only' ? QIS.red : QIS.navy}
                    strokeWidth={1.5}
                    dot={false}
                    connectNulls
                    isAnimationActive={false}
                  />
                  {yKeys.includes('Unit (prem_ref)') ? (
                    <Line
                      type="monotone"
                      dataKey="Unit (prem_ref)"
                      name="prem_ref / F"
                      stroke="#94a3b8"
                      strokeWidth={1.2}
                      strokeDasharray="4 3"
                      dot={false}
                      connectNulls
                      isAnimationActive={false}
                    />
                  ) : null}
                </>
              )}
            </LineChart>
          </ResponsiveContainer>
        )}
      </ChartZoomFrame>
      <p className="text-[9px] text-slate-400 mt-1">
        {isRatio
          ? '实线 cashflow_ratio = total_receive÷total_pay（含手数与 L）；虚线 unit_ratio = mid/F（不含 L）。无开仓或缺腿为空点。'
          : '纵轴为开仓日单位权利金 / forward（%）。无开仓日为空点。'}
      </p>
    </div>
  );
}
