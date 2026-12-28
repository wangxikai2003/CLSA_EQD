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
import { DollarGammaResponse, fetchDollarGamma } from '../../services/api_v1';

type Side = 'net' | 'call' | 'put';
type DgProduct = 'HO' | 'IO' | 'MO' | 'AU' | 'CU' | 'SC' | 'GC' | 'CL' | 'ES';

const PRODUCT_TABS: { id: DgProduct; label: string }[] = [
  { id: 'HO', label: 'HO' },
  { id: 'IO', label: 'IO' },
  { id: 'MO', label: 'MO' },
  { id: 'AU', label: 'AU 金' },
  { id: 'CU', label: 'CU 铜' },
  { id: 'SC', label: 'SC 油' },
  { id: 'GC', label: 'GC' },
  { id: 'CL', label: 'CL' },
  { id: 'ES', label: 'ES' },
];

const fmt = (v: number) => {
  const a = Math.abs(v);
  const sign = v < 0 ? '-' : '';
  if (a >= 1e8) return `${sign}${(a / 1e8).toFixed(2)}亿`;
  if (a >= 1e4) return `${sign}${(a / 1e4).toFixed(1)}万`;
  return v.toFixed(0);
};

function heat(v: number, maxAbs: number): string {
  if (!maxAbs || !Number.isFinite(v)) return '#f8fafc';
  const x = Math.max(-1, Math.min(1, v / maxAbs));
  if (x >= 0) {
    const t = x;
    return `rgb(${Math.round(255 - t * 255)},${Math.round(255 - t * 255)},${Math.round(255 - t * (255 - 102))})`;
  }
  const t = -x;
  return `rgb(${Math.round(255 - t * (255 - 210))},${Math.round(255 - t * (255 - 10))},${Math.round(255 - t * (255 - 16))})`;
}

interface Props {
  product?: string;
  tradeDate?: string;
}

const DollarGammaView: React.FC<Props> = ({ product = 'IO', tradeDate }) => {
  const initial = (PRODUCT_TABS.some((p) => p.id === product) ? product : 'IO') as DgProduct;
  const [prod, setProd] = useState<DgProduct>(initial);
  const [data, setData] = useState<DollarGammaResponse | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [side, setSide] = useState<Side>('net');
  /** Net 模式下是否半透明叠 Call/Put；默认关，可选手动打开。 */
  const [netShowLegs, setNetShowLegs] = useState(false);
  const [expiry, setExpiry] = useState<string>('all');

  useEffect(() => {
    if (PRODUCT_TABS.some((p) => p.id === product)) setProd(product as DgProduct);
  }, [product]);

  useEffect(() => {
    const ac = new AbortController();
    setErr(null);
    fetchDollarGamma(prod, tradeDate || undefined, ac.signal)
      .then((d) => {
        setData(d);
        setExpiry('all');
      })
      .catch((e) => {
        if (ac.signal.aborted) return;
        setData(null);
        setErr(String(e));
      });
    return () => ac.abort();
  }, [prod, tradeDate]);

  const cellMap = useMemo(() => {
    const m = new Map<string, DollarGammaResponse['cells'][number]>();
    for (const c of data?.cells || []) m.set(`${c.expiry}|${c.strike}`, c);
    return m;
  }, [data]);

  const maxAbs = useMemo(() => {
    let m = 0;
    for (const c of data?.cells || []) {
      if (side === 'net' && netShowLegs) {
        m = Math.max(m, Math.abs(c.net), Math.abs(c.call), Math.abs(c.put));
      } else if (side === 'net') {
        m = Math.max(m, Math.abs(c.net));
      } else {
        m = Math.max(m, Math.abs(c[side]));
      }
    }
    return m || 1;
  }, [data, side, netShowLegs]);

  const bars = useMemo(() => {
    if (!data) return [];
    const rows =
      expiry === 'all'
        ? data.by_strike.map((r) => ({
            strike: r.strike,
            value: r[side],
            call: r.call,
            put: r.put,
            net: r.net,
          }))
        : data.strikes.map((k) => {
            const c = cellMap.get(`${expiry}|${k}`);
            return {
              strike: k,
              value: c ? c[side] : 0,
              call: c?.call ?? 0,
              put: c?.put ?? 0,
              net: c?.net ?? 0,
            };
          });
    return rows.filter((r) => r.value !== 0 || r.call !== 0 || r.put !== 0);
  }, [data, expiry, side, cellMap]);

  return (
    <div className="bg-white rounded-lg border border-slate-200 p-4 flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-bold text-[#000066] text-sm">Dollar Gamma</h3>
        <div className="flex items-center gap-2 text-[10px]">
          <div className="flex gap-1">
            {PRODUCT_TABS.map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => setProd(p.id)}
                className={`px-2 py-1 font-bold rounded border ${
                  prod === p.id
                    ? 'bg-[#000066] text-white border-[#000066]'
                    : 'bg-white text-slate-500 border-slate-200'
                }`}
              >
                {p.label}
              </button>
            ))}
          </div>
          {(['net', 'call', 'put'] as Side[]).map((s) => (
            <button
              key={s}
              type="button"
              onClick={() => setSide(s)}
              className={`px-2 py-1 font-bold rounded border ${
                side === s ? 'bg-[#000066] text-white border-[#000066]' : 'bg-white text-slate-500 border-slate-200'
              }`}
            >
              {s === 'net' ? 'Net' : s === 'call' ? 'Call' : 'Put'}
            </button>
          ))}
          {side === 'net' && (
            <label className="inline-flex items-center gap-1 px-1.5 py-1 text-slate-500 cursor-pointer select-none">
              <input
                type="checkbox"
                className="accent-[#000066]"
                checked={netShowLegs}
                onChange={(e) => setNetShowLegs(e.target.checked)}
              />
              叠 Call/Put
            </label>
          )}
          <select
            className="border rounded px-2 py-1 font-mono"
            value={expiry}
            onChange={(e) => setExpiry(e.target.value)}
          >
            <option value="all">All expiries</option>
            {(data?.expiries || []).map((x) => (
              <option key={x} value={x}>
                {x}
              </option>
            ))}
          </select>
          <span className="text-slate-400 font-mono">
            {data?.trade_date || '—'} · F {data?.spot?.toFixed?.(prod === 'AU' ? 2 : 0) ?? '—'}
          </span>
        </div>
      </div>
      <p className="text-[9px] text-slate-400">
        {data?.formula || 'sign * γ * m * F² * 0.01 * OI'} · 认购为正、认沽为负。
        {side === 'net'
          ? netShowLegs
            ? ' Net 下已叠半透明 Call（蓝）/ Put（红）。'
            : ' Net 可勾选「叠 Call/Put」查看分腿。'
          : ''}
        {data ? ` 用了 ${data.n_used} 张，缺 IV ${data.n_skipped_no_iv}，缺 OI ${data.n_skipped_no_oi}。` : ''}
      </p>
      {err && <div className="text-xs text-[#D20A10]">{err}</div>}
      <div className="h-56">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={bars} margin={{ top: 8, right: 8, left: 8, bottom: 0 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
            <XAxis dataKey="strike" tick={{ fontSize: 9 }} interval="preserveStartEnd" />
            <YAxis tick={{ fontSize: 9 }} tickFormatter={fmt} width={56} />
            <Tooltip
              formatter={(v: number, name: string) => [fmt(Number(v)), name]}
              labelFormatter={(l) => `K ${l}`}
            />
            {side === 'net' ? (
              <>
                {netShowLegs && <Legend wrapperStyle={{ fontSize: 10 }} />}
                {netShowLegs && (
                  <>
                    <Bar dataKey="call" name="Call" fill="#000066" fillOpacity={0.35} />
                    <Bar dataKey="put" name="Put" fill="#D20A10" fillOpacity={0.35} />
                  </>
                )}
                <Bar dataKey="net" name="Net" fill="#000066" fillOpacity={0.92} />
              </>
            ) : (
              <Bar dataKey="value" fill={side === 'call' ? '#000066' : '#D20A10'} />
            )}
          </BarChart>
        </ResponsiveContainer>
      </div>
      <div className="overflow-auto border border-slate-100 rounded max-h-[320px]">
        <table className="text-[9px] font-mono border-collapse">
          <thead className="bg-slate-50 sticky top-0">
            <tr>
              <th className="px-1 py-1 text-left text-[#000066]">Expiry</th>
              {(data?.strikes || []).map((k) => (
                <th key={k} className="px-1 py-1 text-right font-normal text-slate-500">
                  {k}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {(data?.expiries || []).map((exp) => (
              <tr key={exp} className={expiry !== 'all' && expiry !== exp ? 'opacity-40' : ''}>
                <td className="px-1 py-0.5 whitespace-nowrap text-[#000066]">{exp}</td>
                {(data?.strikes || []).map((k) => {
                  const c = cellMap.get(`${exp}|${k}`);
                  const v = c ? c[side] : null;
                  return (
                    <td
                      key={k}
                      className="px-1 py-0.5 text-right"
                      style={{ background: v == null ? undefined : heat(v, maxAbs) }}
                      title={v == null ? '' : `${fmt(v)}  OI C ${c?.call_oi ?? 0} / P ${c?.put_oi ?? 0}`}
                    >
                      {v == null || v === 0 ? '' : fmt(v)}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};

export default DollarGammaView;
