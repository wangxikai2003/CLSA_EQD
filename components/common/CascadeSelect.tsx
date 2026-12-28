import React, { useEffect, useMemo, useState } from 'react';

export type CascadeOption = {
  id: string;
  name: string;
  assetClass: string;
  market: string;
  instrument: string;
  disabled?: boolean;
  hint?: string;
};

type Props = {
  items: CascadeOption[];
  value: string;
  onChange: (id: string) => void;
  label?: string;
  className?: string;
  /** When false, changing the cascade does not replace a value that is outside the new leaf. */
  autoPick?: boolean;
};

const selectClass =
  'px-2 py-1.5 text-xs font-bold border border-slate-200 rounded-md bg-slate-50 text-[#000066] focus:outline-none focus:ring-2 focus:ring-[#000066]';

const INSTRUMENT_LABEL: Record<string, string> = {
  INDEX: 'INDEX',
  SINGLE_STOCK: 'SINGLE STOCK',
  FX: 'FX',
  BASKET: 'BASKET',
  FUTURE: 'FUTURE',
  OPTION: 'OPTION',
};

const ASSET_ORDER = ['EQUITY', 'COMMODITY', 'FX'];
const MARKET_ORDER = ['CN', 'HK', 'US', 'EU_JP_KR', 'FX'];

function ordered(values: string[], order: string[]): string[] {
  return [...values].sort((a, b) => {
    const ia = order.indexOf(a);
    const ib = order.indexOf(b);
    if (ia === -1 && ib === -1) return a.localeCompare(b);
    if (ia === -1) return 1;
    if (ib === -1) return -1;
    return ia - ib;
  });
}

function pickDefaultInstrument(kinds: string[]): string {
  if (kinds.includes('INDEX')) return 'INDEX';
  if (kinds.includes('OPTION')) return 'OPTION';
  if (kinds.includes('FUTURE')) return 'FUTURE';
  if (kinds.includes('SINGLE_STOCK')) return 'SINGLE_STOCK';
  return kinds[0] || '';
}

function pathOf(item: CascadeOption | undefined) {
  if (!item) return null;
  return { assetClass: item.assetClass, market: item.market, instrument: item.instrument };
}

const CascadeSelect: React.FC<Props> = ({
  items,
  value,
  onChange,
  label,
  className = '',
  autoPick = true,
}) => {
  const selected = items.find((item) => item.id === value);
  const initial = pathOf(selected) || pathOf(items.find((item) => !item.disabled)) || pathOf(items[0]);
  const [assetClass, setAssetClass] = useState(initial?.assetClass || '');
  const [market, setMarket] = useState(initial?.market || '');
  const [instrument, setInstrument] = useState(initial?.instrument || '');
  const [q, setQ] = useState('');

  useEffect(() => {
    const hit = items.find((item) => item.id === value);
    if (!hit) return;
    setAssetClass(hit.assetClass);
    setMarket(hit.market);
    setInstrument(hit.instrument);
  }, [items, value]);

  const assetClasses = useMemo(
    () => ordered([...new Set(items.map((item) => item.assetClass))], ASSET_ORDER),
    [items],
  );

  const markets = useMemo(
    () => ordered([...new Set(items.filter((item) => item.assetClass === assetClass).map((item) => item.market))], MARKET_ORDER),
    [items, assetClass],
  );

  const instruments = useMemo(
    () =>
      [...new Set(items.filter((item) => item.assetClass === assetClass && item.market === market).map((item) => item.instrument))],
    [items, assetClass, market],
  );

  useEffect(() => {
    if (!assetClasses.length) return;
    if (!assetClasses.includes(assetClass)) setAssetClass(assetClasses.includes('EQUITY') ? 'EQUITY' : assetClasses[0]);
  }, [assetClasses, assetClass]);

  useEffect(() => {
    if (!markets.length) return;
    if (!markets.includes(market)) setMarket(markets.includes('CN') ? 'CN' : markets[0]);
  }, [markets, market]);

  useEffect(() => {
    if (!instruments.length) return;
    if (!instruments.includes(instrument)) setInstrument(pickDefaultInstrument(instruments));
  }, [instruments, instrument]);

  const options = useMemo(() => {
    const qq = q.trim().toLowerCase();
    return items.filter((item) => {
      if (item.assetClass !== assetClass || item.market !== market || item.instrument !== instrument) return false;
      if (!qq) return true;
      return (
        item.id.toLowerCase().includes(qq) ||
        item.name.toLowerCase().includes(qq) ||
        item.market.toLowerCase().includes(qq)
      );
    });
  }, [items, assetClass, market, instrument, q]);

  useEffect(() => {
    if (!autoPick || !options.length) return;
    if (options.some((item) => item.id === value && !item.disabled)) return;
    const next = options.find((item) => !item.disabled);
    if (next && next.id !== value) onChange(next.id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [assetClass, market, instrument, options.map((item) => item.id).join(','), autoPick]);

  const showInstrument = instruments.length > 1 || assetClass === 'EQUITY' || assetClass === 'COMMODITY';

  return (
    <div className={`flex flex-col gap-1 min-w-[180px] ${className}`}>
      {label && <span className="text-[10px] font-bold text-slate-500 uppercase">{label}</span>}
      <div className="flex flex-wrap gap-1">
        <select
          className={selectClass}
          value={assetClass}
          onChange={(e) => setAssetClass(e.target.value)}
          title="Asset class"
          disabled={!assetClasses.length}
        >
          {assetClasses.map((item) => (
            <option key={item} value={item}>
              {item}
            </option>
          ))}
        </select>
        <select
          className={selectClass}
          value={market}
          onChange={(e) => setMarket(e.target.value)}
          title="Market"
          disabled={!markets.length}
        >
          {markets.length === 0 ? (
            <option value="">—</option>
          ) : (
            markets.map((item) => (
              <option key={item} value={item}>
                {item}
              </option>
            ))
          )}
        </select>
        {showInstrument && (
          <select
            className={selectClass}
            value={instrument}
            onChange={(e) => setInstrument(e.target.value)}
            title="Instrument"
            disabled={!instruments.length}
          >
            {instruments.map((item) => (
              <option key={item} value={item}>
                {INSTRUMENT_LABEL[item] || item}
              </option>
            ))}
          </select>
        )}
      </div>
      <input
        className={`${selectClass} w-full`}
        placeholder="Search ticker / name"
        value={q}
        onChange={(e) => setQ(e.target.value)}
      />
      <select
        className={`${selectClass} w-full`}
        value={options.some((item) => item.id === value) ? value : ''}
        onChange={(e) => onChange(e.target.value)}
        disabled={!options.length}
        title="Product"
      >
        {!options.length && <option value="">No tickers</option>}
        {options.map((item) => (
          <option key={item.id} value={item.id} disabled={item.disabled}>
            {item.name && item.name !== item.id ? `${item.id}  ${item.name}` : item.id}
            {item.disabled ? ` (${item.hint || 'unavailable'})` : ''}
          </option>
        ))}
      </select>
    </div>
  );
};

export default CascadeSelect;
