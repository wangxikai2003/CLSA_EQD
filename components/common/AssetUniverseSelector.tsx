import React, { useEffect, useMemo, useState } from 'react';
import { CorrTarget, fetchCorrUniverse } from '../../services/api_v1';
import CascadeSelect, { CascadeOption } from './CascadeSelect';

type Props = {
  value: string;
  onChange: (symbol: string) => void;
  requiredCapability?: string;
  label?: string;
  className?: string;
};

const AssetUniverseSelector: React.FC<Props> = ({
  value,
  onChange,
  requiredCapability,
  label,
  className = '',
}) => {
  const [targets, setTargets] = useState<Array<CorrTarget & { market?: string; asset_class?: string }>>([]);

  useEffect(() => {
    const ac = new AbortController();
    fetchCorrUniverse({ signal: ac.signal })
      .then((payload) => {
        if (ac.signal.aborted) return;
        setTargets(payload.targets || []);
      })
      .catch(() => setTargets([]));
    return () => ac.abort();
  }, []);

  const items: CascadeOption[] = useMemo(() => {
    return targets
      .filter((target) => !requiredCapability || (target.capabilities || []).includes(requiredCapability))
      .map((target) => ({
        id: target.symbol,
        name: target.name || target.symbol,
        assetClass: target.asset_class || 'EQUITY',
        market: target.market || 'US',
        instrument: target.instrument || 'INDEX',
      }));
  }, [targets, requiredCapability]);

  return <CascadeSelect items={items} value={value} onChange={onChange} label={label} className={className} />;
};

export default AssetUniverseSelector;
