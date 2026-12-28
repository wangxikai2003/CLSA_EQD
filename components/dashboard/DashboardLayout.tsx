import React, { useState } from 'react';
import YieldCurveView from './YieldCurveView';
import VolAnalyticsView from './VolAnalyticsView';
import OptionTQuoteBoard, { StrikePickPayload } from './OptionTQuoteBoard';
import MarketDataCorrPanel from './MarketDataCorrPanel';
import DollarGammaView from './DollarGammaView';
import RvIvPredictView from './RvIvPredictView';
import SpreadView from './SpreadView';
import MomentsView from './MomentsView';
import CarryView from './CarryView';
import MarketProductPicker from './MarketProductPicker';
import { ProductCode } from '../../services/api';
import { MarketCap } from '../../services/api_v1';

interface Props {
  product: ProductCode;
  tradeDate: string;
  onProductChange?: (p: ProductCode) => void;
  onStrikePick?: (payload: StrikePickPayload) => void;
}

type SubId = 'yield' | 'vol' | 'tquote' | 'rviv' | 'corr' | 'carry' | 'dgamma' | 'spread' | 'moments';

const SUB_CAP: Partial<Record<SubId, MarketCap>> = {
  vol: 'cone',
  tquote: 'tquote',
  rviv: 'rviv',
  dgamma: 'dgamma',
};

const DashboardLayout: React.FC<Props> = ({ product, tradeDate, onStrikePick }) => {
  const [sub, setSub] = useState<SubId>('vol');
  const [mktProduct, setMktProduct] = useState<string>(product || 'IO');
  const cap = SUB_CAP[sub];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-[#000066]">Market Data</h2>
          <p className="text-[11px] text-slate-500">
            Yield · Vol · T-Quote · RV/IV · Corr · Carry · Dollar Γ · Spread · Moments · A股/港股/美股/上期所/欧美商品
          </p>
        </div>
        <div className="flex items-center gap-2">
          {cap && <MarketProductPicker value={mktProduct} onChange={setMktProduct} cap={cap} />}
          <span className="text-[10px] font-mono text-slate-400">{tradeDate || 'latest'}</span>
        </div>
      </div>

      <div className="flex flex-wrap gap-1 bg-slate-100 p-1 rounded-lg w-fit">
        {([
          ['yield', 'Yield Curve'],
          ['vol', 'Vol Analytics'],
          ['tquote', 'T-Quote'],
          ['rviv', 'RV/IV Predict'],
          ['corr', 'Corr'],
          ['carry', 'Carry'],
          ['dgamma', 'Dollar Γ'],
          ['spread', 'Spread'],
          ['moments', 'Moments'],
        ] as const).map(([id, label]) => (
          <button
            key={id}
            onClick={() => setSub(id)}
            className={`px-3 py-1.5 text-xs font-bold rounded-md transition ${
              sub === id ? 'bg-white text-[#000066] shadow' : 'text-slate-500'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      <div className="min-h-[560px]">
        {sub === 'yield' && <YieldCurveView asof={tradeDate || undefined} />}
        {sub === 'vol' && <VolAnalyticsView product={mktProduct} tradeDate={tradeDate || undefined} />}
        {sub === 'tquote' && (
          <OptionTQuoteBoard
            product={mktProduct}
            tradeDate={tradeDate || undefined}
            onStrikePick={onStrikePick}
          />
        )}
        {sub === 'rviv' && <RvIvPredictView product={mktProduct} />}
        {sub === 'corr' && <MarketDataCorrPanel />}
        {sub === 'carry' && <CarryView />}
        {sub === 'dgamma' && <DollarGammaView product={mktProduct} tradeDate={tradeDate || undefined} />}
        {sub === 'spread' && <SpreadView />}
        {sub === 'moments' && <MomentsView />}
      </div>
    </div>
  );
};

export default DashboardLayout;
