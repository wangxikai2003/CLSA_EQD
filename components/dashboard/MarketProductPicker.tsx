import React, { useEffect, useMemo, useState } from 'react';
import { fetchMarketProducts, MarketCap, MarketProduct } from '../../services/api_v1';

interface Props {
  value: string;
  onChange: (id: string) => void;
  cap?: MarketCap;
}

const MarketProductPicker: React.FC<Props> = ({ value, onChange, cap }) => {
  const [products, setProducts] = useState<MarketProduct[]>([]);

  useEffect(() => {
    const ac = new AbortController();
    fetchMarketProducts(ac.signal)
      .then((d) => setProducts(d.products || []))
      .catch(() => setProducts([]));
    return () => ac.abort();
  }, []);

  const groups = useMemo(() => {
    const filtered = products.filter((p) => p.available && (!cap || p.caps?.[cap]));
    const order: string[] = [];
    const map = new Map<string, MarketProduct[]>();
    for (const p of filtered) {
      if (!map.has(p.group_label)) {
        map.set(p.group_label, []);
        order.push(p.group_label);
      }
      map.get(p.group_label)!.push(p);
    }
    return order.map((label) => ({ label, items: map.get(label)! }));
  }, [products, cap]);

  useEffect(() => {
    const ids = groups.flatMap((g) => g.items.map((p) => p.id));
    if (ids.length && !ids.includes(value)) onChange(ids[0]);
  }, [groups, value, onChange]);

  if (!groups.length) {
    return (
      <div className="flex gap-1">
        {['HO', 'IO', 'MO'].map((p) => (
          <button
            key={p}
            type="button"
            onClick={() => onChange(p)}
            className={`px-2 py-1 text-[10px] font-bold rounded border ${
              value === p ? 'bg-[#000066] text-white border-[#000066]' : 'bg-white text-slate-500 border-slate-200'
            }`}
          >
            {p}
          </button>
        ))}
      </div>
    );
  }

  return (
    <div className="flex flex-wrap items-center gap-2">
      {groups.map((g) => (
        <div key={g.label} className="flex items-center gap-1">
          <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">{g.label}</span>
          {g.items.map((p) => (
            <button
              key={p.id}
              type="button"
              title={p.label}
              onClick={() => onChange(p.id)}
              className={`px-2 py-1 text-[10px] font-bold rounded border ${
                value === p.id ? 'bg-[#000066] text-white border-[#000066]' : 'bg-white text-slate-500 border-slate-200'
              }`}
            >
              {p.id}
            </button>
          ))}
        </div>
      ))}
    </div>
  );
};

export default MarketProductPicker;
