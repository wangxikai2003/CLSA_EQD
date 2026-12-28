import React, { useEffect, useMemo, useState } from 'react';
import { fetchMarketProducts, MarketCap, MarketProduct } from '../../services/api_v1';
import CascadeSelect from '../common/CascadeSelect';
import { marketProductsToCascade } from '../../utils/marketCascade';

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
      .then((payload) => setProducts(payload.products || []))
      .catch(() => setProducts([]));
    return () => ac.abort();
  }, []);

  const items = useMemo(() => marketProductsToCascade(products, cap), [products, cap]);

  useEffect(() => {
    if (items.length && !items.some((item) => item.id === value)) onChange(items[0].id);
  }, [items, value, onChange]);

  return <CascadeSelect items={items} value={value} onChange={onChange} label="品种" className="min-w-[240px]" />;
};

export default MarketProductPicker;
