/**
 * Point-in-time inspector drawer for Autocallable Snowball (CITIC / MerQube).
 */
import React, { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import {
  QisAutocallInspectResponse,
  QisAutocallParams,
  QisAutocallStrategyType,
  fetchAutocallSnowballInspect,
} from '../../services/api_v1';

const AutocallableSnowballInspector: React.FC<{
  chartDate: string | null;
  strategyType: QisAutocallStrategyType;
  params: QisAutocallParams;
}> = ({ chartDate, strategyType, params }) => {
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [snap, setSnap] = useState<QisAutocallInspectResponse | null>(null);

  useEffect(() => {
    if (!chartDate) return;
    const ac = new AbortController();
    setOpen(true);
    setLoading(true);
    setErr(null);
    fetchAutocallSnowballInspect(
      {
        date: chartDate,
        strategy_type: strategyType,
        market: params.market,
        universe: params.universe,
        start: params.start,
        end: params.end,
        preset: params.preset,
        vol_target: params.vol_target,
        deduction_pa: params.deduction_pa,
        coupon_barrier: params.coupon_barrier,
      },
      ac.signal,
    )
      .then((r) => setSnap(r))
      .catch((e) => {
        if (e?.name === 'AbortError') return;
        setErr(String(e?.message || e));
      })
      .finally(() => setLoading(false));
    return () => ac.abort();
  }, [
    chartDate,
    strategyType,
    params.market,
    params.universe,
    params.start,
    params.end,
    params.preset,
    params.vol_target,
    params.deduction_pa,
    params.coupon_barrier,
  ]);

  if (!open) return null;

  const body = (
    <div className="fixed inset-0 z-[80] flex justify-end bg-black/30" onClick={() => setOpen(false)}>
      <div
        className="w-full max-w-xl h-full bg-white shadow-xl border-l border-slate-200 overflow-y-auto"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="sticky top-0 bg-white border-b border-slate-100 px-4 py-3 flex items-center justify-between">
          <div>
            <div className="text-sm font-bold text-[#000066]">Date Inspector</div>
            <div className="text-[11px] text-slate-500">{snap?.date || chartDate}</div>
          </div>
          <button type="button" className="p-1 rounded hover:bg-slate-100" onClick={() => setOpen(false)}>
            <X size={16} />
          </button>
        </div>
        <div className="p-4 space-y-3 text-[12px]">
          {loading && <div className="text-slate-500">Loading…</div>}
          {err && <div className="text-[#D20A10]">{err}</div>}
          {!loading && snap && strategyType === 'citic' && (
            <>
              <div className="grid grid-cols-2 gap-2">
                <Info label="期货合约" value={String(snap.fut_code || '—')} />
                <Info label="动作" value={String(snap.action || '—')} />
                <Info label="目标权重" value={fmt(snap.w_target)} />
                <Info label="执行权重" value={fmt(snap.w_exec)} />
                <Info label="ΔW" value={fmt(snap.dw)} />
                <Info label="6M σ" value={fmt(snap.sigma_6m)} />
                <Info label="Repo q" value={fmt(snap.repo_q)} />
                <Info label="Rate" value={fmt(snap.rate)} />
                <Info label="Spot" value={fmt(snap.spot, 2)} />
                <Info label="Fut settle" value={fmt(snap.front_settle, 2)} />
              </div>
              <div className="text-xs font-bold text-[#000066] mt-2">10 个子策略切片</div>
              <div className="overflow-x-auto">
                <table className="w-full text-[11px]">
                  <thead>
                    <tr className="text-left text-slate-500 border-b">
                      <th className="py-1 pr-2">#</th>
                      <th className="py-1 pr-2">状态</th>
                      <th className="py-1 pr-2">建仓日</th>
                      <th className="py-1 pr-2">S0</th>
                      <th className="py-1 pr-2">S/S0</th>
                      <th className="py-1 pr-2">τ</th>
                      <th className="py-1">Δ</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(snap.tranches || []).map((t) => (
                      <tr key={String(t.id)} className="border-b border-slate-50">
                        <td className="py-1 pr-2">{String(t.id)}</td>
                        <td className="py-1 pr-2">{String(t.status)}</td>
                        <td className="py-1 pr-2">{String(t.start_date || '—')}</td>
                        <td className="py-1 pr-2">{fmt(t.S0 as number, 2)}</td>
                        <td className="py-1 pr-2">{fmt(t.ratio as number)}</td>
                        <td className="py-1 pr-2">{fmt(t.tau as number)}</td>
                        <td className="py-1">{fmt(t.delta as number)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
          {!loading && snap && strategyType === 'merqube_caie' && (
            <>
              <div className="grid grid-cols-2 gap-2">
                <Info label="L1 Index" value={fmt(snap.layer1?.index as number)} />
                <Info label="Leverage" value={fmt(snap.layer1?.leverage as number)} />
                <Info label="w_front" value={fmt(snap.layer1?.w_front as number)} />
                <Info label="w_next" value={fmt(snap.layer1?.w_next as number)} />
                <Info label="Live batches" value={String(snap.n_live ?? '—')} />
                <Info label="Net MTM%" value={fmt(snap.trs?.net_mtm_pct as number)} />
              </div>
              <div className="text-xs font-bold text-[#000066] mt-2">当日梯队快照</div>
              <div className="overflow-x-auto max-h-80">
                <table className="w-full text-[11px]">
                  <thead>
                    <tr className="text-left text-slate-500 border-b">
                      <th className="py-1 pr-2">ID</th>
                      <th className="py-1 pr-2">状态</th>
                      <th className="py-1 pr-2">剩余年</th>
                      <th className="py-1 pr-2">MTM%</th>
                      <th className="py-1">票息</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(snap.scatter || []).map((t) => (
                      <tr key={t.batch_id} className="border-b border-slate-50">
                        <td className="py-1 pr-2">{t.batch_id}</td>
                        <td className="py-1 pr-2">{t.status}</td>
                        <td className="py-1 pr-2">{fmt(t.remaining_years)}</td>
                        <td className="py-1 pr-2">{fmt(t.mtm_pct)}</td>
                        <td className="py-1">{pct(t.coupon_pa)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );

  return createPortal(body, document.body);
};

function Info({ label, value }: { label: string; value: string }) {
  return (
    <div className="bg-slate-50 rounded px-2 py-1.5">
      <div className="text-[10px] text-slate-500">{label}</div>
      <div className="font-mono text-[#000066]">{value}</div>
    </div>
  );
}

function fmt(v: number | null | undefined, digits = 4) {
  if (v == null || !Number.isFinite(Number(v))) return '—';
  return Number(v).toFixed(digits);
}

function pct(v: number | null | undefined) {
  if (v == null || !Number.isFinite(Number(v))) return '—';
  return `${(Number(v) * 100).toFixed(2)}%`;
}

export default AutocallableSnowballInspector;
