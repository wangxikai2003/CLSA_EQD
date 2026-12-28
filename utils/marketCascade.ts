import type { CascadeOption } from '../components/common/CascadeSelect';
import type { CarryInstrument } from '../services/api_v1/carry';
import type { MarketCap, MarketProduct, SynthProductMeta } from '../services/api_v1';

const MARKET_GROUP: Record<string, { assetClass: string; market: string }> = {
  cn_equity: { assetClass: 'EQUITY', market: 'CN' },
  hk_equity: { assetClass: 'EQUITY', market: 'HK' },
  us_equity: { assetClass: 'EQUITY', market: 'US' },
  shfe: { assetClass: 'COMMODITY', market: 'CN' },
  overseas_cmdty: { assetClass: 'COMMODITY', market: 'US' },
};

const CARRY_MARKET: Record<string, { assetClass: string; market: string }> = {
  a_shares: { assetClass: 'EQUITY', market: 'CN' },
  hk_equities: { assetClass: 'EQUITY', market: 'HK' },
  us_equities: { assetClass: 'EQUITY', market: 'US' },
  gold: { assetClass: 'COMMODITY', market: 'CN' },
  copper: { assetClass: 'COMMODITY', market: 'CN' },
  energy: { assetClass: 'COMMODITY', market: 'CN' },
};

const US_CARRY = new Set(['GC', 'HG', 'CL', 'ES', 'NQ']);

function marketInstrument(product: MarketProduct): string {
  if (product.kind === 'option' || product.kind === 'opra') return product.kind === 'opra' ? 'SINGLE_STOCK' : 'OPTION';
  if (product.kind === 'futures') return 'FUTURE';
  if (product.id.includes('.')) return 'SINGLE_STOCK';
  return 'INDEX';
}

export function marketProductsToCascade(products: MarketProduct[], cap?: MarketCap): CascadeOption[] {
  return products
    .filter((product) => product.available && (!cap || product.caps?.[cap]))
    .map((product) => {
      const group = MARKET_GROUP[product.group] || { assetClass: 'EQUITY', market: 'CN' };
      const name = product.label.replace(new RegExp(`^${product.id}\\s*`), '') || product.label;
      return {
        id: product.id,
        name,
        assetClass: group.assetClass,
        market: group.market,
        instrument: marketInstrument(product),
      };
    });
}

export function carryInstrumentsToCascade(instruments: CarryInstrument[]): CascadeOption[] {
  return instruments.map((item) => {
    const base = CARRY_MARKET[item.asset_class] || { assetClass: 'EQUITY', market: 'CN' };
    const market = US_CARRY.has(item.id) ? 'US' : base.market;
    return {
      id: item.id,
      name: item.name,
      assetClass: base.assetClass,
      market,
      instrument: 'FUTURE',
      disabled: item.status !== 'available',
      hint: item.status,
    };
  });
}

const CN_FUTURES = new Set(['IH', 'IF', 'IM', 'IC']);

export function synthProductsToCascade(products: SynthProductMeta[]): CascadeOption[] {
  return products.map((product) => {
    const equity = product.asset_class === 'equity' || CN_FUTURES.has(product.product) || product.product === 'ES';
    const us = product.product === 'ES' || product.product === 'GC' || product.product === 'CL';
    return {
      id: product.product,
      name: product.name,
      assetClass: equity ? 'EQUITY' : 'COMMODITY',
      market: us ? 'US' : 'CN',
      instrument: 'FUTURE',
    };
  });
}
