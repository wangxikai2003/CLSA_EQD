import React, { useMemo, useState } from 'react';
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

type CpKey = 'call' | 'put';
type TenorKey = 'near_atm' | 'far_otm';

const CP_OPTS: { id: CpKey; label: string }[] = [
  { id: 'call', label: 'Call' },
  { id: 'put', label: 'Put' },
];

const TENOR_OPTS: { id: TenorKey; label: string; hint: string }[] = [
  { id: 'near_atm', label: '近端 ATM', hint: '策略近月 ATM 选约反解 IV' },
  { id: 'far_otm', label: '远端 OTM', hint: '策略远端目标 δ OTM 选约反解 IV' },
];

const SERIES_META: Record<
  string,
  { dataKey: keyof QisVolRvIvHistory; label: string; color: string }
> = {
  near_atm_call: { dataKey: 'near_atm_call', label: '近端 ATM Call', color: QIS.navy },
  near_atm_put: { dataKey: 'near_atm_put', label: '近端 ATM Put', color: QIS.red },
  far_otm_call: { dataKey: 'far_otm_call', label: '远端 OTM Call', color: QIS.goldStroke },
  far_otm_put: { dataKey: 'far_otm_put', label: '远端 OTM Put', color: QIS.blue },
};

function segBtn(active: boolean) {
  return `px-2 py-1 text-[10px] font-bold ${
    active ? 'bg-[#000066] text-white' : 'bg-white text-slate-600'
  }`;
}

function toPct(v: number | null | undefined): number | null {
  if (v == null || !Number.isFinite(Number(v))) return null;
  return Number(v) * 100;
}

export default function QisVolRvIvChart({ history }: { history?: QisVolRvIvHistory | null }) {
  const [cps, setCps] = useState<Record<CpKey, boolean>>({ call: true, put: false });
  const [tenors, setTenors] = useState<Record<TenorKey, boolean>>({
    near_atm: true,
    far_otm: false,
  });
  const [showRv, setShowRv] = useState(false);

  const chartData = useMemo(() => {
    if (!history?.dates?.length) return [];
    const n = history.dates.length;
    const rows: Record<string, string | number | null>[] = [];
    for (let i = 0; i < n; i += 1) {
      const row: Record<string, string | number | null> = {
        d: String(history.dates[i]).slice(0, 10),
      };
      for (const meta of Object.values(SERIES_META)) {
        const arr = history[meta.dataKey] as (number | null)[] | undefined;
        row[meta.label] = toPct(arr?.[i]);
      }
      row['RV 30D'] = toPct(history.rv_30?.[i]);
      rows.push(row);
    }
    return rows;
  }, [history]);

  const activeKeys = useMemo(() => {
    const keys: string[] = [];
    for (const t of TENOR_OPTS) {
      if (!tenors[t.id]) continue;
      for (const c of CP_OPTS) {
        if (!cps[c.id]) continue;
        keys.push(`${t.id}_${c.id}`);
      }
    }
    return keys;
  }, [cps, tenors]);

  const yKeys = useMemo(() => {
    const labels = activeKeys.map((k) => SERIES_META[k].label);
    if (showRv) labels.push('RV 30D');
    return labels;
  }, [activeKeys, showRv]);

  if (!history?.dates?.length) {
    return (
      <div className="bg-white rounded-lg border border-slate-200 p-4">
        <h3 className="font-bold text-[#000066] text-sm mb-1">反解 IV 时间序列</h3>
        <p className="text-[11px] text-slate-400">暂无 IV 历史（需回测结果含 iv_history）。</p>
      </div>
    );
  }

  const otm = history.meta?.target_otm_delta;

  return (
    <div className="bg-white rounded-lg border border-slate-200 p-4">
      <div className="flex flex-wrap items-center gap-2 mb-2">
        <h3 className="font-bold text-[#000066] text-sm">反解 IV 时间序列</h3>
        <span className="text-[10px] text-slate-400">
          与 Vol RV 选约一致的 option_iv 反解 IV
          {otm != null ? ` · 远端目标δ=${Number(otm).toFixed(2)}` : ''}
        </span>
      </div>
      <div className="flex flex-wrap items-center gap-2 mb-3">
        <span className="text-[10px] font-bold text-slate-500">Call/Put</span>
        <div className="flex rounded-md border border-slate-200 overflow-hidden">
          {CP_OPTS.map((c) => (
            <button
              key={c.id}
              type="button"
              className={segBtn(cps[c.id])}
              onClick={() => setCps((prev) => ({ ...prev, [c.id]: !prev[c.id] }))}
            >
              {c.label}
            </button>
          ))}
        </div>
        <span className="text-[10px] font-bold text-slate-500 ml-1">期限</span>
        <div className="flex rounded-md border border-slate-200 overflow-hidden">
          {TENOR_OPTS.map((t) => (
            <button
              key={t.id}
              type="button"
              title={t.hint}
              className={segBtn(tenors[t.id])}
              onClick={() => setTenors((prev) => ({ ...prev, [t.id]: !prev[t.id] }))}
            >
              {t.label}
            </button>
          ))}
        </div>
        <span className="text-[10px] font-bold text-slate-500 ml-1">叠加</span>
        <div className="flex rounded-md border border-slate-200 overflow-hidden">
          <button
            type="button"
            className={segBtn(showRv)}
            title="现货收盘收益率 30 交易日滚动年化实现波动"
            onClick={() => setShowRv((v) => !v)}
          >
            RV 30D
          </button>
        </div>
      </div>

      {!yKeys.length ? (
        <p className="text-[11px] text-slate-400 py-2">请至少选择一组 Call/Put 与近端/远端。</p>
      ) : (
        <ChartZoomFrame data={chartData} yKeys={yKeys} recalcMode="none" height={300}>
          {(win) => (
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={win.data}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="d" tick={{ fontSize: 9 }} minTickGap={40} />
                <YAxis
                  tick={{ fontSize: 10 }}
                  tickFormatter={(v: number) => `${Number(v).toFixed(1)}%`}
                  domain={win.yDomain ?? ['auto', 'auto']}
                  allowDataOverflow={!!win.yDomain}
                  width={48}
                />
                <Tooltip
                  contentStyle={{ fontSize: 11 }}
                  formatter={(v: number) =>
                    v == null || !Number.isFinite(v) ? '—' : `${Number(v).toFixed(2)}%`
                  }
                />
                <Legend wrapperStyle={{ fontSize: 10 }} />
                {activeKeys.map((k) => {
                  const meta = SERIES_META[k];
                  return (
                    <Line
                      key={k}
                      type="monotone"
                      dataKey={meta.label}
                      name={meta.label}
                      stroke={meta.color}
                      dot={false}
                      strokeWidth={1.5}
                      connectNulls
                    />
                  );
                })}
                {showRv ? (
                  <Line
                    type="monotone"
                    dataKey="RV 30D"
                    name="RV 30D"
                    stroke="#64748B"
                    dot={false}
                    strokeWidth={1.5}
                    strokeDasharray="4 3"
                    connectNulls
                  />
                ) : null}
              </LineChart>
            </ResponsiveContainer>
          )}
        </ChartZoomFrame>
      )}
      <p className="text-[9px] text-slate-400 mt-1">
        近端 ATM：与开仓相同的近月、距 forward 最近且 C/P 共有行权价。远端 OTM：与策略相同的递延到期 +
        目标 |δ| 选约。RV 30D = 现货日收益滚动 30 日标准差 × √252。单位均为年化波动 %。
      </p>
    </div>
  );
}
