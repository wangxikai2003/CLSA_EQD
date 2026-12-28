
import React, { useState, useMemo, useEffect } from 'react';
import { OptionLeg, PositionType, OptionType, AnalysisResult, VolSurfaceModel, InterpolationMethod } from './types';
import StrategyBuilder from './components/StrategyBuilder';
import ExoticPricer from './components/ExoticPricer';
import ExoticWorkbench from './components/ExoticWorkbench/ExoticWorkbench';
import VolatilitySurfaceChart from './components/VolatilitySurface';
import BoosterResearch from './components/BoosterResearch';
import DashboardLayout from './components/dashboard/DashboardLayout';
import CarryView from './components/dashboard/CarryView';
import QisView from './components/dashboard/QisView';
import EventDrivenStudyView from './components/dashboard/EventDrivenStudyView';
import { PayoffChart, GreeksChart, GreekOverlaySeries } from './components/Charts';
import StrikeAxisToggle from './components/StrikeAxisToggle';
import { generateAnalysisData, calculateStrategyGreeks, calculateProbabilities, attachVanillaGreekScenarios, GREEK_TIME_SCENARIOS, GREEK_VOL_SCENARIOS } from './services/pricingEngine';
import { fitVolSurface, fitJwSviSurface, RAW_VOL_DATA, applyJwDeltas, ZERO_JW_DELTA } from './services/volatilityService';
import { fetchSurface, fetchProducts, fetchDates, ProductCode, SurfaceResponse, ProductInfo, JwParams, SurfaceSide } from './services/api';
import JwParamPanel from './components/JwParamPanel';
import { StrikeAxisMode } from './utils/strikeAxis';
import { BRAND, CHART_SERIES } from './utils/brand';
import QuantCopilotDrawer from './components/agent/QuantCopilotDrawer';
import { replaceAgentContext, setAgentContext, setCopilotDrawerOpen } from './store/agentContextStore';
import { Activity, BarChart2, TrendingUp, Settings, Zap, ChevronDown, Anchor, Shield, TrendingDown, ZoomIn, Maximize2, MoveHorizontal, MoveVertical, Layers, Grid, BarChart3, Microscope, Split, RefreshCw, Calculator, Copy, Link2, Database, Globe, Server, LineChart, ArrowLeftRight, CalendarClock, Sparkles } from 'lucide-react';

// Tabs Enum
enum ActiveTab {
    VANILLA = 'Vanilla',
    EXOTIC = 'Exotics',
    RESEARCH = 'Booster',
    VOL_SURFACE = 'Vol Surface',
    MARKET = 'Market Data',
    CARRY = 'Carry',
    QIS = 'QIS',
    EVENT_DRIVEN = 'Event',
}

const PRODUCT_LABEL: Record<ProductCode, string> = {
  HO: 'HO 上证50',
  IO: 'IO 沪深300',
  MO: 'MO 中证1000',
};

const App: React.FC = () => {
  // Global Market State
  const [spotPrice, setSpotPrice] = useState<number>(4000); 
  
  // Volatility State
  const [volStrategy, setVolStrategy] = useState<'surface' | 'flat'>('surface');
  const [flatVol, setFlatVol] = useState<number>(0.20);
  const [volShift, setVolShift] = useState<number>(0); 
  const [volSlope, setVolSlope] = useState<number>(0);
  
  // Volatility Model State
  const [volMethod, setVolMethod] = useState<InterpolationMethod>('JW SVI');
  const [volModel, setVolModel] = useState<VolSurfaceModel | undefined>(undefined);
  const [jwDelta, setJwDelta] = useState<JwParams>({ ...ZERO_JW_DELTA });
  const [product, setProduct] = useState<ProductCode>('IO');
  const [tradeDate, setTradeDate] = useState<string>('');
  const [surfaceSide, setSurfaceSide] = useState<SurfaceSide>('otm');
  const [availableDates, setAvailableDates] = useState<string[]>([]);
  const [productsInfo, setProductsInfo] = useState<ProductInfo[]>([]);
  const [surfaceMeta, setSurfaceMeta] = useState<SurfaceResponse | null>(null);
  const [apiStatus, setApiStatus] = useState<'loading' | 'live' | 'offline'>('loading');
  const [surfaceLoading, setSurfaceLoading] = useState(false);
  const [apiError, setApiError] = useState<string>('');

  // Correlation State (Worst-Of)
  const [structureMode, setStructureMode] = useState<'single' | 'worst-of'>('single');
  const [rho, setRho] = useState(0.5);

  const [riskFreeRate, setRiskFreeRate] = useState<number>(0.02);
  
  // Navigation
  const [activeTab, setActiveTab] = useState<ActiveTab>(ActiveTab.VANILLA);
  // Market Intel → Exotic barrier sync
  const [barrierFill, setBarrierFill] = useState<{ ko?: number; ki?: number; barrier?: number; strike?: number } | null>(null);
  const [showLegacyExotic, setShowLegacyExotic] = useState(false);
  // Bumped when entering Volatility Surface so dates/surface re-fetch after GCS hot updates
  const [surfaceDataEpoch, setSurfaceDataEpoch] = useState(0);

  const appModuleTag =
    activeTab === ActiveTab.QIS
      ? 'qis'
      : activeTab === ActiveTab.EXOTIC
        ? 'exotic_pricer'
        : activeTab === ActiveTab.VOL_SURFACE
          ? 'vol_surface'
          : activeTab === ActiveTab.CARRY
              ? 'general'
              : activeTab === ActiveTab.EVENT_DRIVEN
              ? 'event_driven'
              : activeTab === ActiveTab.MARKET
                ? 'correlation'
                : activeTab === ActiveTab.RESEARCH
                  ? 'exotic_pricer'
                  : 'general';

  // Tab switch fully replaces context so Booster/Exotic params cannot leak into QIS/Event.
  // Child views refill details via useSyncAgentContext (replace).
  useEffect(() => {
    replaceAgentContext({
      viewName: String(activeTab),
      moduleTag: appModuleTag as any,
      activeRunId: null,
      focusTarget: null,
      activeParams: {},
      kpiSummary: {},
    });
  }, [activeTab, appModuleTag]);

  // Shell market params only for pricing/surface tabs — never merge into QIS/Event.
  useEffect(() => {
    if (
      activeTab !== ActiveTab.VANILLA &&
      activeTab !== ActiveTab.VOL_SURFACE &&
      activeTab !== ActiveTab.RESEARCH
    ) {
      return;
    }
    setAgentContext({
      activeParams: { product, tradeDate, volMethod },
      kpiSummary: { spotPrice, flatVol, apiStatus },
    });
  }, [activeTab, product, tradeDate, volMethod, spotPrice, flatVol, apiStatus]);

  // Load product catalog once
  useEffect(() => {
      fetchProducts()
        .then(list => {
          setProductsInfo(list);
          setApiStatus('live');
        })
        .catch(err => {
          setApiStatus('offline');
          setApiError(String(err));
          const model = fitVolSurface(RAW_VOL_DATA, 'Cubic Spline', 6600);
          setVolModel(model);
          setSpotPrice(6600);
        });
  }, []);

  // Enter Volatility Surface tab → pull latest dates/surface (page refresh also remounts)
  useEffect(() => {
      if (activeTab === ActiveTab.VOL_SURFACE) {
        setSurfaceDataEpoch((e) => e + 1);
      }
  }, [activeTab]);

  // Load dates when product changes
  useEffect(() => {
      if (apiStatus !== 'live') return;
      fetchDates(product, surfaceSide)
        .then(ds => {
          setAvailableDates(ds);
          const latest = ds[ds.length - 1] || '';
          setTradeDate(prev => (prev && ds.includes(prev) ? prev : latest));
        })
        .catch(err => setApiError(String(err)));
  }, [product, surfaceSide, apiStatus, surfaceDataEpoch]);

  // Reset JW deltas when product/date/side changes
  useEffect(() => {
      setJwDelta({ ...ZERO_JW_DELTA });
  }, [product, tradeDate, surfaceSide]);

  // Load surface when product/date/side changes
  useEffect(() => {
      if (apiStatus !== 'live' || !tradeDate) return;
      let cancelled = false;
      setSurfaceLoading(true);
      fetchSurface(product, tradeDate, surfaceSide)
        .then(surf => {
          if (cancelled) return;
          setSurfaceMeta(surf);
          setSpotPrice(surf.spot);
          if (surf.r != null && Number.isFinite(surf.r)) setRiskFreeRate(surf.r);
          setApiError('');
        })
        .catch(err => {
          if (cancelled) return;
          setApiError(String(err));
        })
        .finally(() => {
          if (!cancelled) setSurfaceLoading(false);
        });
      return () => { cancelled = true; };
  }, [product, tradeDate, surfaceSide, apiStatus, surfaceDataEpoch]);

  // Rebuild vol model from cached surface + method + JW deltas
  useEffect(() => {
      if (!surfaceMeta) return;
      if (volMethod === 'JW SVI') {
        const slices = applyJwDeltas(surfaceMeta.slices, jwDelta);
        setVolModel(fitJwSviSurface(slices, surfaceMeta.spot));
      } else {
        setVolModel(fitVolSurface(surfaceMeta.points, volMethod, surfaceMeta.spot));
      }
  }, [surfaceMeta, volMethod, jwDelta]);

  // Analysis View State
  const [chartRangeX, setChartRangeX] = useState<number>(0.20); 
  const [chartRangeY, setChartRangeY] = useState<number>(1.1);  
  const [showDecomposition, setShowDecomposition] = useState<boolean>(false);
  const [vanillaXAxisMode, setVanillaXAxisMode] = useState<StrikeAxisMode>('sticky_delta');
  const [showTimeSlices, setShowTimeSlices] = useState<boolean>(true);
  const [showVolBumps, setShowVolBumps] = useState<boolean>(true);

  const TIME_OVERLAY_COLORS = [BRAND.navy20, BRAND.navy40, BRAND.navy60, BRAND.ink];
  const VOL_OVERLAY_COLORS = [BRAND.navy60, BRAND.citicRed, BRAND.ink];

  const greekOverlays = (dataKey: string): GreekOverlaySeries[] | undefined => {
    if (showDecomposition) return undefined;
    const series: GreekOverlaySeries[] = [];
    if (showTimeSlices) {
      GREEK_TIME_SCENARIOS.forEach((sc, idx) => {
        series.push({
          dataKey: `${dataKey}_${sc.key}`,
          color: TIME_OVERLAY_COLORS[idx % TIME_OVERLAY_COLORS.length],
          name: sc.label,
          dash: '4 2',
        });
      });
    }
    if (showVolBumps) {
      GREEK_VOL_SCENARIOS.forEach((sc, idx) => {
        series.push({
          dataKey: `${dataKey}_${sc.key}`,
          color: VOL_OVERLAY_COLORS[idx % VOL_OVERLAY_COLORS.length],
          name: sc.label,
        });
      });
    }
    return series.length ? series : undefined;
  };

  // Strategy State (Tab 1)
  const [legs, setLegs] = useState<OptionLeg[]>([]);

  // Compute Effective Legs based on Vol Strategy
  const effectiveLegs = useMemo(() => {
      if (volStrategy === 'flat') {
          return legs.map(leg => ({
              ...leg,
              iv: flatVol // Override individual leg IV with global flat IV
          }));
      }
      return legs;
  }, [legs, volStrategy, flatVol]);

  const handleRiskFreeRateChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const newRate = parseFloat(e.target.value);
    setRiskFreeRate(newRate);
    setLegs(prevLegs => prevLegs.map(leg => ({ ...leg, r: newRate })));
  };

  const handleStrategyChange = (e: React.ChangeEvent<HTMLSelectElement>) => {
    const strategy = e.target.value;
    if (!strategy) return;
    
    const ttm = 90 / 365; // 3 Months default
    // Initial IV: If Surface mode, predict. If Flat mode, use flatVol.
    const atmVol = (volStrategy === 'surface' && volModel) ? volModel.predict(spotPrice, ttm) : flatVol;

    const common = {
        iv: atmVol, 
        t: ttm, 
        r: riskFreeRate,
    };
    const id = () => Math.random().toString(36).substr(2, 9);
    
    const getIv = (k: number) => {
        if (volStrategy === 'flat') return flatVol;
        return volModel ? volModel.predict(k, ttm) : atmVol;
    };

    let newLegs: OptionLeg[] = [];

    switch(strategy) {
        case 'booster':
             // 4-Leg Booster Structure (Call Spread + Put Spread)
             const k_atm = spotPrice;
             const k_cap = spotPrice * 1.05;
             const k_put = spotPrice * 0.95;
             const k_prot = spotPrice * 0.85;

             newLegs = [
                { ...common, id: id(), type: OptionType.CALL, position: PositionType.LONG, strike: k_atm, iv: getIv(k_atm), quantity: 1.0 },
                { ...common, id: id(), type: OptionType.CALL, position: PositionType.SHORT, strike: k_cap, iv: getIv(k_cap), quantity: 1.0 },
                { ...common, id: id(), type: OptionType.PUT, position: PositionType.SHORT, strike: k_put, iv: getIv(k_put), quantity: 1.0 },
                { ...common, id: id(), type: OptionType.PUT, position: PositionType.LONG, strike: k_prot, iv: getIv(k_prot), quantity: 1.0 },
            ];
            break;
        case 'bull-call':
            newLegs = [
                { ...common, id: id(), type: OptionType.CALL, position: PositionType.LONG, strike: spotPrice, iv: getIv(spotPrice), quantity: 1 },
                { ...common, id: id(), type: OptionType.CALL, position: PositionType.SHORT, strike: spotPrice * 1.05, iv: getIv(spotPrice * 1.05), quantity: 1 },
            ];
            break;
        case 'straddle':
            newLegs = [
                { ...common, id: id(), type: OptionType.CALL, position: PositionType.LONG, strike: spotPrice, iv: getIv(spotPrice), quantity: 1 },
                { ...common, id: id(), type: OptionType.PUT, position: PositionType.LONG, strike: spotPrice, iv: getIv(spotPrice), quantity: 1 },
            ];
            break;
    }
    setLegs(newLegs);
    e.target.value = "";
  };

  // Derived Analysis Data (Uses effectiveLegs)
  const chartData = useMemo(() => {
    if (effectiveLegs.length === 0) return [];
    
    // 1. Generate Aggregate (Pass correlation params)
    const baseData = generateAnalysisData(
        effectiveLegs, 
        spotPrice, 
        chartRangeX, 
        volShift, 
        volSlope,
        structureMode === 'worst-of',
        rho
    );

    // 2. If Decomposition is Active, generate individual leg data and merge
    if (showDecomposition) {
        // Note: For decomposition, we pass the same global slope/shift
        const legDatasets = effectiveLegs.map(leg => generateAnalysisData([leg], spotPrice, chartRangeX, volShift, volSlope));
        
        return baseData.map((point, i) => {
            const merged: any = { ...point };
            effectiveLegs.forEach((leg, idx) => {
                const legPoint = legDatasets[idx][i];
                if (legPoint) {
                    merged[`pnl_${leg.id}`] = legPoint.pnl;
                    merged[`delta_${leg.id}`] = legPoint.delta;
                    merged[`gamma_${leg.id}`] = legPoint.gamma;
                    merged[`vega_${leg.id}`] = legPoint.vega;
                    merged[`theta_${leg.id}`] = legPoint.theta;
                    merged[`vanna_${leg.id}`] = legPoint.vanna;
                    merged[`volga_${leg.id}`] = legPoint.volga;
                    merged[`rho_${leg.id}`] = legPoint.rho;
                    merged[`skewRisk_${leg.id}`] = legPoint.skewRisk;
                    // Correlation risk decomposition usually doesn't make sense per leg in a basket context same way, omitting
                }
            });
            return merged;
        });
    }

    if (showTimeSlices || showVolBumps) {
        return attachVanillaGreekScenarios(baseData, effectiveLegs, volShift, volSlope);
    }

    return baseData; 
  }, [effectiveLegs, spotPrice, riskFreeRate, chartRangeX, volShift, volSlope, showDecomposition, structureMode, rho, showTimeSlices, showVolBumps]);

  const currentGreeks = useMemo(() => {
      return calculateStrategyGreeks(effectiveLegs, spotPrice, volShift, volSlope);
  }, [effectiveLegs, spotPrice, volShift, volSlope]);

  const stats: AnalysisResult = useMemo(() => {
      if (effectiveLegs.length === 0) return { totalPrice: 0, breakEvenPoints: [], maxProfit: 0, maxLoss: 0, winRate: 0 };
      return calculateProbabilities(effectiveLegs, spotPrice, volShift, volSlope);
  }, [effectiveLegs, spotPrice, volShift, volSlope]);

  const structMetrics = useMemo(() => {
      if (effectiveLegs.length === 0) return null;
      // Metrics depend on Strikes/Qty, so we can use legs or effectiveLegs
      const longCalls = effectiveLegs.filter(l => l.type === OptionType.CALL && l.position === PositionType.LONG);
      const shortCalls = effectiveLegs.filter(l => l.type === OptionType.CALL && l.position === PositionType.SHORT);
      const shortPuts = effectiveLegs.filter(l => l.type === OptionType.PUT && l.position === PositionType.SHORT);
      
      const mainLongCall = longCalls.sort((a,b) => a.strike - b.strike)[0];
      const mainShortCall = shortCalls.sort((a,b) => b.strike - a.strike)[0];
      const mainShortPut = shortPuts[0]; 
      
      return {
          participationRate: mainLongCall ? mainLongCall.quantity * 100 : 0,
          capLevel: mainShortCall ? (mainShortCall.strike / spotPrice) * 100 : null,
          protectionLevel: mainShortPut ? (mainShortPut.strike / spotPrice) * 100 : null,
          lowerCallStrike: mainLongCall ? (mainLongCall.strike / spotPrice) * 100 : null,
          putStrike: mainShortPut ? (mainShortPut.strike / spotPrice) * 100 : null,
      };
  }, [effectiveLegs, spotPrice]);

  const COLORS = {
      CLSA_BLUE: BRAND.blue,
      CLSA_YELLOW: BRAND.navy60,
      CITIC_RED: BRAND.citicRed,
      GREEN_RISK: BRAND.navy80,
  };

  const jwBase = surfaceMeta?.slices?.[0]?.jw;

  // Helper to render the Surface Selection Buttons
  const renderVolMethodSelector = () => (
      <div className="flex bg-slate-200 p-0.5 rounded mt-2">
        {(['JW SVI', 'Cubic Spline', 'Local Volatility', 'Stochastic Volatility'] as InterpolationMethod[]).map(m => {
            const activeClass = m === 'JW SVI' || m === 'Local Volatility'
                ? 'bg-[#FFF100] text-[#000066] shadow'
                : m === 'Stochastic Volatility' 
                ? 'bg-[#D20A10] text-white shadow' 
                : 'bg-[#000066] text-white shadow';
            const short = m === 'JW SVI' ? 'JW' : m === 'Cubic Spline' ? 'Cubic' : m === 'Local Volatility' ? 'Local' : 'Stoch';

            return (
                <button 
                    key={m}
                    onClick={() => setVolMethod(m)}
                    className={`flex-1 py-1 text-[9px] font-bold rounded transition text-center leading-tight ${volMethod === m ? activeClass : 'text-slate-500 hover:text-slate-700'}`}
                >
                    {short}
                </button>
            )
        })}
      </div>
  );

  const renderJwControls = (compact = true) =>
    volMethod === 'JW SVI' ? (
      <div className="mt-2">
        <JwParamPanel base={jwBase} delta={jwDelta} onChange={setJwDelta} compact={compact} />
      </div>
    ) : null;

  return (
    <div className="min-h-screen font-sans bg-slate-100 selection:bg-[#FFF100] selection:text-[#000066]">
      <header className="bg-[#000066] border-b border-[#000066] sticky top-0 z-50 shadow-md">
        <div className="max-w-[1600px] mx-auto px-4 py-3 flex justify-between items-center">
          <div className="flex items-center gap-4">
             <div className="flex items-center select-none bg-white rounded px-2 py-1">
                 <img
                    src="/citic-clsa-logo.png"
                    alt="CITIC Securities | CLSA"
                    className="h-7 w-auto"
                    draggable={false}
                 />
             </div>
             <div className="hidden md:block">
               <p className="text-blue-200 text-xs uppercase tracking-widest font-semibold">Exotic Option Architect - Peter Xikai Wang</p>
             </div>
          </div>
          <div className="flex flex-wrap bg-[#000044] rounded p-1 gap-1 max-w-[70%]">
             {[ActiveTab.VANILLA, ActiveTab.EXOTIC, ActiveTab.QIS, ActiveTab.RESEARCH, ActiveTab.VOL_SURFACE, ActiveTab.MARKET, ActiveTab.CARRY, ActiveTab.EVENT_DRIVEN].map(tab => (
                 <button 
                    key={tab}
                    onClick={() => setActiveTab(tab)}
                    className={`px-4 py-1.5 text-xs font-bold rounded transition flex items-center gap-2 ${activeTab === tab ? 'bg-[#FFF100] text-[#000066]' : 'text-blue-200 hover:text-white'}`}
                 >
                    {tab === ActiveTab.VANILLA && <BarChart2 size={14} />}
                    {tab === ActiveTab.EXOTIC && <Zap size={14} />}
                    {tab === ActiveTab.QIS && <Layers size={14} />}
                    {tab === ActiveTab.RESEARCH && <Microscope size={14} />}
                    {tab === ActiveTab.VOL_SURFACE && <Grid size={14} />}
                    {tab === ActiveTab.MARKET && <LineChart size={14} />}
                    {tab === ActiveTab.CARRY && <ArrowLeftRight size={14} />}
                    {tab === ActiveTab.EVENT_DRIVEN && <CalendarClock size={14} />}
                    {tab}
                 </button>
             ))}
          </div>
          <button
            type="button"
            onClick={() => setCopilotDrawerOpen(true)}
            className="ml-2 inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-bold rounded bg-[#FFF100] text-[#000066] hover:brightness-95"
            title="ASK Agent"
          >
            <Sparkles size={14} />
            ASK Agent
          </button>
        </div>
      </header>

      <QuantCopilotDrawer />

      <main className="max-w-[1600px] mx-auto px-4 py-8">
        
        {/* --- TAB 1: VANILLA & STRUCTURES --- */}
        <div className={activeTab === ActiveTab.VANILLA ? 'block' : 'hidden'}>
            <div className="grid grid-cols-1 xl:grid-cols-12 gap-6">
                <div className="xl:col-span-3 space-y-6">
                     <div className="bg-white rounded-lg p-4 shadow-sm border border-slate-200">
                        <label className="block text-xs font-bold text-slate-500 uppercase mb-2 flex items-center gap-2">
                             <Zap size={14} className="text-[#000066]" /> Quick Strategy
                        </label>
                        <div className="relative">
                            <select 
                                onChange={handleStrategyChange}
                                className="w-full pl-3 pr-8 py-2 bg-slate-50 text-sm text-[#000066] font-bold border border-slate-200 rounded-md focus:outline-none focus:ring-2 focus:ring-[#000066] appearance-none cursor-pointer hover:bg-slate-100 transition"
                                defaultValue=""
                            >
                                <option value="" disabled>Select a Template...</option>
                                <option value="booster">Booster (Leveraged Upside)</option>
                                <option value="bull-call">Bull Call Spread</option>
                                <option value="straddle">Straddle</option>
                            </select>
                            <div className="absolute inset-y-0 right-0 pr-2 flex items-center pointer-events-none text-slate-400">
                                <ChevronDown size={14} />
                            </div>
                        </div>
                     </div>

                    <StrategyBuilder 
                        legs={legs} 
                        setLegs={setLegs} 
                        marketSpot={spotPrice} 
                        riskFreeRate={riskFreeRate}
                        volModel={volModel}
                        volShift={volShift}
                        volSlope={volSlope}
                        volStrategy={volStrategy}
                        flatVol={flatVol}
                    />
                </div>

                <div className="xl:col-span-6 space-y-6">
                    <div className="bg-white rounded-lg p-6 shadow-md border border-slate-200 min-h-[400px]">
                        <div className="flex flex-wrap justify-between items-center gap-2 mb-6">
                            <h2 className="text-xl font-bold text-[#000066] flex items-center gap-2">
                                <TrendingUp className="text-[#000066]" />
                                Payoff & Greeks
                            </h2>
                            <div className="flex items-center gap-2 flex-wrap justify-end">
                              <StrikeAxisToggle mode={vanillaXAxisMode} onChange={setVanillaXAxisMode} />
                              <button
                                  type="button"
                                  onClick={() => setShowTimeSlices(!showTimeSlices)}
                                  className={`flex items-center gap-2 text-xs font-bold px-3 py-1.5 rounded-full border transition ${showTimeSlices && !showDecomposition ? 'bg-[#000066] text-white border-[#000066]' : 'bg-white text-slate-500 border-slate-200 hover:border-slate-300'}`}
                                  title="Overlay t=T/3, T/2, 2T/3, T"
                              >
                                  Time slices
                              </button>
                              <button
                                  type="button"
                                  onClick={() => setShowVolBumps(!showVolBumps)}
                                  className={`flex items-center gap-2 text-xs font-bold px-3 py-1.5 rounded-full border transition ${showVolBumps && !showDecomposition ? 'bg-[#000066] text-white border-[#000066]' : 'bg-white text-slate-500 border-slate-200 hover:border-slate-300'}`}
                                  title="Overlay vol+5, vol+10, vol+20"
                              >
                                  Vol bumps
                              </button>
                              <button 
                                  onClick={() => setShowDecomposition(!showDecomposition)}
                                  className={`flex items-center gap-2 text-xs font-bold px-3 py-1.5 rounded-full border transition ${showDecomposition ? 'bg-[#000066] text-white border-[#000066]' : 'bg-white text-slate-500 border-slate-200 hover:border-slate-300'}`}
                              >
                                  <Split size={14} /> Decomposition
                              </button>
                            </div>
                        </div>
                        {effectiveLegs.length > 0 ? (
                            <div className="space-y-6">
                                <div className="w-full">
                                    <PayoffChart 
                                        data={chartData} 
                                        marketSpot={spotPrice} 
                                        yScale={chartRangeY} 
                                        legs={showDecomposition ? effectiveLegs : undefined}
                                        xAxisMode={vanillaXAxisMode}
                                    />
                                </div>

                                {/* Taylor Series Expansion Display */}
                                <div className="bg-slate-50 rounded border border-slate-200 p-4 shadow-inner">
                                    <h3 className="text-xs font-bold text-slate-500 uppercase flex items-center gap-2 mb-3">
                                        <Calculator size={14} className="text-[#000066]" /> PnL Attribution (Taylor Expansion)
                                    </h3>
                                    
                                    {/* Numeric Substitution Row */}
                                    <div className="flex flex-wrap items-center justify-center gap-2 text-xs font-mono text-slate-600">
                                        <span className="font-bold">dP</span>
                                        <span>≈</span>
                                        
                                        <span className="text-[#D20A10] font-bold">{currentGreeks.delta.toFixed(2)}</span>
                                        <span>·dS</span>
                                        <span>+</span>

                                        <span className="text-[#000066] font-bold">{(0.5 * currentGreeks.gamma).toFixed(5)}</span>
                                        <span>·(dS)²</span>
                                        <span>+</span>

                                        <span className="text-[#000066] font-bold">{currentGreeks.vega.toFixed(2)}</span>
                                        <span>·dσ</span>
                                        <span>+</span>

                                        <span className="text-[#000066] font-bold">{currentGreeks.theta.toFixed(2)}</span>
                                        <span>·dt</span>
                                        <span>+</span>
                                        <span className="text-[#000066] font-bold">{currentGreeks.rho.toFixed(2)}</span>
                                        <span>·dr</span>
                                    </div>
                                </div>

                                {/* Greeks Grid */}
                                <div className="grid grid-cols-2 gap-6">
                                    {/* Row 1: Delta & Vega (Swapped Correlation Risk) */}
                                    <div className="bg-slate-50 p-3 rounded border border-slate-200 shadow-sm">
                                        <h4 className="text-xs font-bold mb-2 uppercase text-center flex items-center justify-center gap-1" style={{color: COLORS.CITIC_RED}}><Activity size={12} /> Delta</h4>
                                        <GreeksChart 
                                            data={chartData} 
                                            marketSpot={spotPrice} 
                                            dataKey="delta" 
                                            color={COLORS.CITIC_RED} 
                                            name="Delta" 
                                            yScale={chartRangeY}
                                            xAxisMode={vanillaXAxisMode} 
                                            overlaySeries={greekOverlays('delta')}
                                            legs={showDecomposition ? effectiveLegs : undefined}
                                        />
                                    </div>
                                    
                                    <div className="bg-slate-50 p-3 rounded border border-slate-200 shadow-sm">
                                        <h4 className="text-xs font-bold mb-2 uppercase text-center flex items-center justify-center gap-1" style={{color: COLORS.CLSA_BLUE}}><Activity size={12} /> Vega</h4>
                                        <GreeksChart 
                                            data={chartData} 
                                            marketSpot={spotPrice} 
                                            dataKey="vega" 
                                            color={COLORS.CLSA_BLUE} 
                                            name="Vega" 
                                            yScale={chartRangeY}
                                            xAxisMode={vanillaXAxisMode} 
                                            overlaySeries={greekOverlays('vega')}
                                            legs={showDecomposition ? effectiveLegs : undefined}
                                        />
                                    </div>

                                    {/* Row 2: Correlation Risk & Skew Risk */}
                                    <div className="bg-slate-50 p-3 rounded border border-slate-200 shadow-sm relative">
                                        {structureMode !== 'worst-of' && (
                                            <div className="absolute inset-0 bg-white/80 z-10 flex items-center justify-center text-xs text-slate-400 font-bold backdrop-blur-sm rounded">
                                                Enable "Worst-Of" Mode for Correlation Risk
                                            </div>
                                        )}
                                        <h4 className="text-xs font-bold mb-2 uppercase text-center flex items-center justify-center gap-1 text-[#000066]"><Link2 size={12} /> Correlation Risk</h4>
                                        <GreeksChart 
                                            data={chartData} 
                                            marketSpot={spotPrice} 
                                            dataKey="correlationRisk" 
                                            color={COLORS.CLSA_YELLOW} // Yellow
                                            name="Correlation Risk" 
                                            yScale={chartRangeY}
                                            xAxisMode={vanillaXAxisMode} 
                                            // No time/vol overlays: worst-of MC is too heavy to rerun per scenario
                                        />
                                    </div>

                                    <div className="bg-slate-50 p-3 rounded border border-slate-200 shadow-sm">
                                        <h4 className="text-xs font-bold mb-2 uppercase text-center flex items-center justify-center gap-1 text-[#000066]"><Activity size={12} /> Skew Risk</h4>
                                        <GreeksChart 
                                            data={chartData} 
                                            marketSpot={spotPrice} 
                                            dataKey="skewRisk" 
                                            color={COLORS.GREEN_RISK} 
                                            name="Skew Risk" 
                                            yScale={chartRangeY}
                                            xAxisMode={vanillaXAxisMode} 
                                            overlaySeries={greekOverlays('skewRisk')}
                                            legs={showDecomposition ? effectiveLegs : undefined}
                                        />
                                    </div>

                                    {/* Row 3: Theta & Gamma */}
                                    <div className="bg-slate-50 p-3 rounded border border-slate-200 shadow-sm">
                                        <h4 className="text-xs font-bold mb-2 uppercase text-center flex items-center justify-center gap-1" style={{color: COLORS.CLSA_YELLOW}}><Activity size={12} /> Theta</h4>
                                        <GreeksChart 
                                            data={chartData} 
                                            marketSpot={spotPrice} 
                                            dataKey="theta" 
                                            color={COLORS.CLSA_YELLOW} 
                                            name="Theta" 
                                            yScale={chartRangeY}
                                            xAxisMode={vanillaXAxisMode} 
                                            overlaySeries={greekOverlays('theta')}
                                            legs={showDecomposition ? effectiveLegs : undefined}
                                        />
                                    </div>

                                    <div className="bg-slate-50 p-3 rounded border border-slate-200 shadow-sm">
                                        <h4 className="text-xs font-bold mb-2 uppercase text-center flex items-center justify-center gap-1" style={{color: COLORS.CLSA_BLUE}}><Activity size={12} /> Gamma</h4>
                                        <GreeksChart 
                                            data={chartData} 
                                            marketSpot={spotPrice} 
                                            dataKey="gamma" 
                                            color={COLORS.CLSA_BLUE} 
                                            name="Gamma" 
                                            yScale={chartRangeY}
                                            xAxisMode={vanillaXAxisMode} 
                                            overlaySeries={greekOverlays('gamma')}
                                            legs={showDecomposition ? effectiveLegs : undefined}
                                        />
                                    </div>

                                    {/* Row 4: Vol Skew Greeks */}
                                    <div className="bg-slate-50 p-3 rounded border border-slate-200 shadow-sm">
                                        <h4 className="text-xs font-bold mb-2 uppercase text-center flex items-center justify-center gap-1 text-[#000066]"><Activity size={12} /> Vanna</h4>
                                        <GreeksChart 
                                            data={chartData} 
                                            marketSpot={spotPrice} 
                                            dataKey="vanna" 
                                            color={CHART_SERIES[5]}
                                            name="Vanna" 
                                            yScale={chartRangeY}
                                            xAxisMode={vanillaXAxisMode} 
                                            overlaySeries={greekOverlays('vanna')}
                                            legs={showDecomposition ? effectiveLegs : undefined}
                                        />
                                    </div>

                                    <div className="bg-slate-50 p-3 rounded border border-slate-200 shadow-sm">
                                        <h4 className="text-xs font-bold mb-2 uppercase text-center flex items-center justify-center gap-1 text-[#000066]"><Activity size={12} /> Volga</h4>
                                        <GreeksChart 
                                            data={chartData} 
                                            marketSpot={spotPrice} 
                                            dataKey="volga" 
                                            color={CHART_SERIES[2]}
                                            name="Volga" 
                                            yScale={chartRangeY}
                                            xAxisMode={vanillaXAxisMode} 
                                            overlaySeries={greekOverlays('volga')}
                                            legs={showDecomposition ? effectiveLegs : undefined}
                                        />
                                    </div>

                                    <div className="bg-slate-50 p-3 rounded border border-slate-200 shadow-sm">
                                        <h4 className="text-xs font-bold mb-2 uppercase text-center flex items-center justify-center gap-1 text-[#000066]"><Activity size={12} /> Rho</h4>
                                        <GreeksChart 
                                            data={chartData} 
                                            marketSpot={spotPrice} 
                                            dataKey="rho" 
                                            color={BRAND.ink}
                                            name="Rho" 
                                            yScale={chartRangeY}
                                            xAxisMode={vanillaXAxisMode} 
                                            overlaySeries={greekOverlays('rho')}
                                            legs={showDecomposition ? effectiveLegs : undefined}
                                        />
                                    </div>
                                </div>
                            </div>
                        ) : (
                            <div className="h-[300px] flex flex-col items-center justify-center text-slate-400">
                                <p>Add legs to see visualization</p>
                            </div>
                        )}
                    </div>
                </div>

                <div className="xl:col-span-3 space-y-6">
                    <div className="bg-white rounded-lg p-6 shadow-md border border-slate-200">
                        <h2 className="text-[#000066] font-bold mb-4 flex items-center gap-2">
                        <Settings size={18} className="text-[#000066]" /> Market Params
                        </h2>
                        <div className="space-y-4">
                        
                        {/* Layout Change: Spot and Risk-Free Side-by-Side */}
                        <div className="grid grid-cols-2 gap-3 mb-2">
                            <div>
                                <div className="flex justify-between text-xs mb-1">
                                <span className="text-slate-500 font-bold">Spot</span>
                                <span className="font-mono text-[#000066] font-bold">{spotPrice.toFixed(1)}</span>
                                </div>
                                <input 
                                type="range" min="4000" max="8000" step="10" 
                                value={spotPrice} onChange={(e) => setSpotPrice(Number(e.target.value))}
                                className="w-full accent-[#000066] h-1.5 bg-slate-200 rounded-lg appearance-none cursor-pointer"
                                />
                            </div>
                            <div>
                                <div className="flex justify-between text-xs mb-1">
                                <span className="text-slate-500 font-bold">Risk-Free</span>
                                <span className="font-mono text-[#000066] font-bold">{(riskFreeRate * 100).toFixed(1)}%</span>
                                </div>
                                <input 
                                type="range" min="0.0" max="0.2" step="0.005" 
                                value={riskFreeRate} onChange={handleRiskFreeRateChange}
                                className="w-full accent-[#000066] h-1.5 bg-slate-200 rounded-lg appearance-none cursor-pointer"
                                />
                            </div>
                        </div>
                        
                        {/* ENVIRONMENT 1: Volatility Control Section */}
                        <div className="p-3 bg-slate-50 rounded border border-slate-200">
                            <h4 className="text-[10px] font-bold text-slate-400 uppercase mb-3 flex items-center gap-1 border-b border-slate-200 pb-1">
                                Environment 1: Volatility
                            </h4>
                            
                            <div className="flex justify-between items-center mb-3">
                                <span className="text-xs font-bold text-slate-500 uppercase flex items-center gap-1"><RefreshCw size={10}/> Vol Mode</span>
                                <div className="flex bg-slate-200 rounded p-0.5">
                                    <button 
                                        onClick={() => setVolStrategy('flat')}
                                        className={`px-2 py-0.5 text-[10px] font-bold rounded transition ${volStrategy === 'flat' ? 'bg-white text-[#000066] shadow' : 'text-slate-500'}`}
                                    >Flat</button>
                                    <button 
                                        onClick={() => setVolStrategy('surface')}
                                        className={`px-2 py-0.5 text-[10px] font-bold rounded transition ${volStrategy === 'surface' ? 'bg-white text-[#000066] shadow' : 'text-slate-500'}`}
                                    >Surface</button>
                                </div>
                            </div>

                            {volStrategy === 'flat' ? (
                                <div className="mb-2">
                                    <div className="flex justify-between text-xs mb-1">
                                        <span className="text-slate-500">Global Flat IV</span>
                                        <span className="font-mono font-bold text-[#000066]">{(flatVol * 100).toFixed(1)}%</span>
                                    </div>
                                    <input 
                                        type="range" min="0.1" max="0.5" step="0.005" 
                                        value={flatVol} onChange={(e) => setFlatVol(parseFloat(e.target.value))}
                                        className="w-full accent-[#000066] h-1.5 bg-slate-200 rounded-lg appearance-none cursor-pointer"
                                    />
                                </div>
                            ) : (
                                <>
                                    {/* Surface Method Selector inside Tab 1 */}
                                    {renderVolMethodSelector()}
                                    {renderJwControls(true)}

                                    <div className="mb-2 mt-3">
                                        <div className="flex justify-between text-xs mb-1">
                                        <span className="text-slate-500">Vol Shift (Skew)</span>
                                        <span className="font-mono text-[#000066] font-bold">{volShift > 0 ? '+' : ''}{(volShift * 100).toFixed(1)}%</span>
                                        </div>
                                        <input 
                                        type="range" min="-0.3" max="0.3" step="0.005" 
                                        value={volShift} onChange={(e) => setVolShift(parseFloat(e.target.value))}
                                        className="w-full accent-[#000066] h-1.5 bg-slate-200 rounded-lg appearance-none cursor-pointer"
                                        />
                                    </div>
                                </>
                            )}

                            <div>
                                <div className="flex justify-between text-xs mb-1">
                                <span className="text-slate-500">Vol Skew Slope</span>
                                <span className="font-mono text-[#000066] font-bold">{volSlope.toFixed(2)}</span>
                                </div>
                                <input 
                                type="range" min="-0.5" max="0.5" step="0.05" 
                                value={volSlope} onChange={(e) => setVolSlope(parseFloat(e.target.value))}
                                className="w-full accent-[#000066] h-1.5 bg-slate-200 rounded-lg appearance-none cursor-pointer"
                                />
                            </div>
                        </div>

                        {/* ENVIRONMENT 2: Correlation (Rho) Section */}
                        <div className="p-3 bg-slate-50 rounded border border-slate-200">
                            <h4 className="text-[10px] font-bold text-slate-400 uppercase mb-3 flex items-center gap-1 border-b border-slate-200 pb-1">
                                Environment 2: Correlation
                            </h4>
                            
                            <div className="flex justify-between items-center mb-3">
                                <span className="text-xs font-bold text-slate-500 uppercase flex items-center gap-1"><Link2 size={10}/> Basket</span>
                                <div className="flex bg-slate-200 rounded p-0.5">
                                    <button 
                                        onClick={() => setStructureMode('single')}
                                        className={`px-2 py-0.5 text-[10px] font-bold rounded transition ${structureMode === 'single' ? 'bg-white text-[#000066] shadow' : 'text-slate-500'}`}
                                    >Single</button>
                                    <button 
                                        onClick={() => setStructureMode('worst-of')}
                                        className={`px-2 py-0.5 text-[10px] font-bold rounded transition ${structureMode === 'worst-of' ? 'bg-white text-[#000066] shadow' : 'text-slate-500'}`}
                                    >Worst-Of</button>
                                </div>
                            </div>

                            <div className={`transition-opacity duration-300 ${structureMode === 'worst-of' ? 'opacity-100' : 'opacity-40 pointer-events-none'}`}>
                                <div className="flex justify-between text-xs mb-1">
                                    <span className="text-slate-500">Correlation (Rho)</span>
                                    <span className="font-mono font-bold text-[#000066]">{rho.toFixed(2)}</span>
                                </div>
                                <input 
                                    type="range" min="-1.0" max="1.0" step="0.05" 
                                    value={rho} onChange={(e) => setRho(parseFloat(e.target.value))}
                                    className="w-full accent-[#000066] h-1.5 bg-slate-200 rounded-lg appearance-none cursor-pointer"
                                />
                                <div className="flex justify-between text-[9px] text-slate-400 mt-1">
                                    <span>Hedge</span>
                                    <span>Uncorrelated</span>
                                    <span>Perf</span>
                                </div>
                            </div>
                        </div>

                        </div>
                    </div>

                    <div className="bg-white rounded-lg p-5 shadow-md border border-slate-200">
                         <h3 className="font-bold text-[#000066] mb-4 flex items-center gap-2">
                            <Maximize2 size={18} className="text-[#000066]" /> View Controls
                        </h3>
                        <div className="space-y-4">
                            <div>
                                <div className="flex justify-between text-xs mb-1 font-bold text-slate-500 uppercase">
                                    <span>X-Axis Range</span>
                                    <span>{(chartRangeX * 100).toFixed(0)}%</span>
                                </div>
                                <div className="flex items-center gap-2">
                                    <ZoomIn size={14} className="text-slate-400"/>
                                    <input 
                                        type="range" min="0.05" max="0.5" step="0.05" 
                                        value={chartRangeX} onChange={(e) => setChartRangeX(parseFloat(e.target.value))}
                                        className="w-full accent-[#000066] h-1.5 bg-slate-200 rounded-lg appearance-none"
                                    />
                                </div>
                            </div>
                            <div>
                                <div className="flex justify-between text-xs mb-1 font-bold text-slate-500 uppercase">
                                    <span>Y-Axis Scale</span>
                                    <span>{chartRangeY.toFixed(1)}x</span>
                                </div>
                                <div className="flex items-center gap-2">
                                    <MoveVertical size={14} className="text-slate-400"/>
                                    <input 
                                        type="range" min="0.5" max="3.0" step="0.1" 
                                        value={chartRangeY} onChange={(e) => setChartRangeY(parseFloat(e.target.value))}
                                        className="w-full accent-[#000066] h-1.5 bg-slate-200 rounded-lg appearance-none"
                                    />
                                </div>
                            </div>
                        </div>
                    </div>

                     <div className="bg-white rounded-lg p-5 shadow-md border border-slate-200">
                        <h3 className="font-bold text-[#000066] mb-4 flex items-center gap-2">
                            <Shield size={18} className="text-[#000066]" /> Structure Statistics
                        </h3>
                        <div className="space-y-3">
                            <div className="flex items-center justify-between p-3 bg-slate-50 rounded border border-slate-200">
                                    <div className="flex flex-col">
                                        <span className="text-xs font-bold text-slate-500 uppercase">Participation</span>
                                        <span className="text-[10px] text-slate-400">Upside</span>
                                    </div>
                                    <div className="text-right">
                                        <span className="text-xl font-mono font-bold text-[#000066]">
                                        {structMetrics?.participationRate.toFixed(0)}%
                                        </span>
                                    </div>
                            </div>
                              <div className="grid grid-cols-2 gap-3">
                                <div className="p-2 bg-slate-50 rounded border border-slate-200">
                                    <span className="block text-[10px] font-bold text-slate-500 uppercase mb-1">Cap Level</span>
                                    <span className="block text-base font-mono font-bold text-slate-700">
                                    {structMetrics?.capLevel ? `${structMetrics.capLevel.toFixed(0)}%` : 'Unltd'}
                                    </span>
                                </div>
                                <div className="p-2 bg-slate-50 rounded border border-slate-200">
                                    <span className="block text-[10px] font-bold text-slate-500 uppercase mb-1">Protection</span>
                                    <span className="block text-base font-mono font-bold text-[#D20A10]">
                                    {structMetrics?.protectionLevel ? `${structMetrics.protectionLevel.toFixed(0)}%` : 'N/A'}
                                    </span>
                                </div>
                            </div>
                        </div>
                    </div>
                    
                    <div className="bg-white rounded-lg p-5 shadow-md border border-slate-200">
                        <h3 className="font-bold text-[#000066] mb-4 flex items-center gap-2">
                            <Activity size={18} className="text-[#000066]" /> Risk Analysis
                        </h3>
                        <div className="grid grid-cols-1 gap-3 text-sm">
                            <div className="p-3 rounded bg-slate-50 border border-slate-200 flex justify-between items-center">
                                <span className="text-slate-500 text-xs uppercase font-bold">Max Profit</span>
                                <span className="font-mono text-[#000066] font-bold text-lg">
                                    {stats.maxProfit === 'Unlimited' ? '∞' : `$${stats.maxProfit.toFixed(2)}`}
                                </span>
                            </div>
                            <div className="p-3 rounded bg-slate-50 border border-slate-200 flex justify-between items-center">
                                <span className="text-slate-500 text-xs uppercase font-bold">Max Loss</span>
                                <span className="font-mono text-[#D20A10] font-bold text-lg">
                                    {stats.maxLoss === 'Unlimited' ? '∞' : `$${stats.maxLoss.toFixed(2)}`}
                                </span>
                            </div>
                            <div className="p-3 rounded bg-slate-50 border border-slate-200">
                                <span className="block text-slate-500 text-xs uppercase font-bold mb-1">Break-Even Points</span>
                                <span className="block font-mono text-[#000066] font-bold text-sm">
                                    {stats.breakEvenPoints.length > 0 ? stats.breakEvenPoints.map(b => `${((b / spotPrice) * 100).toFixed(2)}%`).join(', ') : 'None'}
                                </span>
                            </div>
                        </div>
                    </div>
                    
                    <div className="bg-white rounded-lg p-5 shadow-md border border-slate-200">
                        <h2 className="text-[#000066] font-bold mb-4 flex items-center gap-2">
                            <BarChart2 size={18} className="text-[#000066]" /> Live Metrics
                        </h2>
                        <div className="grid grid-cols-2 gap-3">
                            <div className="bg-slate-50 p-2 rounded border border-slate-200 text-center col-span-2">
                                <p className="text-[10px] text-slate-500 uppercase font-bold">Net Premium</p>
                                <p className={`text-lg font-mono font-bold ${currentGreeks.price < 0 ? 'text-[#000066]' : 'text-[#D20A10]'}`}>
                                    ${Math.abs(currentGreeks.price).toFixed(2)} {currentGreeks.price > 0 ? 'Dr' : 'Cr'}
                                </p>
                            </div>
                            <div className="bg-slate-50 p-2 rounded border border-slate-200 text-center">
                                <p className="text-[10px] text-slate-500 uppercase font-bold">Win Rate</p>
                                <p className="text-sm font-mono font-bold text-[#000066]">
                                    {(stats.winRate * 100).toFixed(1)}%
                                </p>
                            </div>
                             <div className="bg-slate-50 p-2 rounded border border-slate-200 text-center">
                                <p className="text-[10px] text-slate-500 uppercase font-bold">Delta</p>
                                <p className="text-sm font-mono font-bold text-slate-700">
                                    {currentGreeks.delta.toFixed(2)}
                                </p>
                            </div>
                            <div className="bg-slate-50 p-2 rounded border border-slate-200 text-center">
                                <p className="text-[10px] text-slate-500 uppercase font-bold">Gamma</p>
                                <p className="text-sm font-mono font-bold text-slate-700">
                                    {currentGreeks.gamma.toFixed(4)}
                                </p>
                            </div>
                            <div className="bg-slate-50 p-2 rounded border border-slate-200 text-center">
                                <p className="text-[10px] text-slate-500 uppercase font-bold">Vega</p>
                                <p className="text-sm font-mono font-bold text-slate-700">
                                    {currentGreeks.vega.toFixed(2)}
                                </p>
                            </div>
                            <div className="bg-slate-50 p-2 rounded border border-slate-200 text-center">
                                <p className="text-[10px] text-slate-500 uppercase font-bold">Theta</p>
                                <p className="text-sm font-mono font-bold text-slate-700">
                                    {currentGreeks.theta.toFixed(2)}
                                </p>
                            </div>
                            <div className="bg-slate-50 p-2 rounded border border-slate-200 text-center">
                                <p className="text-[10px] text-slate-500 uppercase font-bold">Rho</p>
                                <p className="text-sm font-mono font-bold text-slate-700">
                                    {currentGreeks.rho.toFixed(2)}
                                </p>
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        </div>

        {/* --- TAB 2: EXOTICS WORKBENCH (mount only when active — avoids API stampede) --- */}
        {activeTab === ActiveTab.EXOTIC && (
        <div className="space-y-6">
             <ExoticWorkbench
               spot={spotPrice}
               r={riskFreeRate}
               vol={flatVol}
               computePaused={showLegacyExotic}
             />
             <details
               className="bg-white rounded-lg border border-slate-200 shadow-sm"
               onToggle={(e) => setShowLegacyExotic((e.target as HTMLDetailsElement).open)}
             >
               <summary className="cursor-pointer px-4 py-3 text-sm font-bold text-slate-500">
                 Legacy Exotic Pricer (Snowball / FCN charts)
                 <span className="ml-2 font-normal text-slate-400">
                   (pauses Workbench GTS while open — avoids Cloud Run overload)
                 </span>
               </summary>
               {showLegacyExotic && (
               <div className="p-2 border-t border-slate-100">
                 <ExoticPricer 
                    spot={spotPrice} 
                    r={riskFreeRate} 
                    vol={flatVol} 
                    volModel={volModel}
                    volMethod={volMethod}
                    onMethodChange={setVolMethod}
                    jwBase={jwBase}
                    jwDelta={jwDelta}
                    onJwDeltaChange={setJwDelta}
                    barrierFill={barrierFill}
                 />
               </div>
               )}
             </details>
        </div>
        )}

        {/* --- TAB 3: VOLATILITY SURFACE --- */}
        <div className={activeTab === ActiveTab.VOL_SURFACE ? 'block' : 'hidden'}>
            <div className="grid grid-cols-1 xl:grid-cols-4 gap-6 xl:h-[820px]">
                <div className="xl:col-span-3 h-[560px] xl:h-full min-h-0">
                    {volModel ? (
                        <VolatilitySurfaceChart 
                            model={volModel} 
                            spot={spotPrice} 
                            method={volMethod}
                            side={surfaceSide}
                            product={product}
                            tradeDate={tradeDate}
                            marketPoints={surfaceMeta?.market_points}
                        />
                    ) : (
                        <div className="flex items-center justify-center h-full bg-white rounded shadow text-slate-400">Loading Model...</div>
                    )}
                </div>
                <div className="xl:col-span-1 space-y-4">
                     
                     {/* 1. Control Panel (Button Slider) */}
                     <div className="bg-white p-4 rounded-lg shadow-md border border-slate-200">
                        <h3 className="font-bold text-[#000066] mb-3 flex items-center gap-2 text-sm uppercase">
                            <Settings size={14}/> Interpolation Method
                        </h3>
                        <div className="flex flex-col gap-2">
                            {(['JW SVI', 'Cubic Spline', 'Local Volatility', 'Stochastic Volatility'] as InterpolationMethod[]).map(m => {
                                let activeColor = 'bg-[#000066] text-white border-[#000066]';
                                if (m === 'JW SVI' || m === 'Local Volatility') activeColor = 'bg-[#FFF100] text-[#000066] border-[#000066]';
                                if (m === 'Stochastic Volatility') activeColor = 'bg-[#D20A10] text-white border-[#D20A10]';

                                return (
                                    <button 
                                        key={m}
                                        onClick={() => setVolMethod(m)}
                                        className={`px-3 py-2 text-xs font-bold rounded border transition text-left flex justify-between items-center ${volMethod === m ? activeColor : 'bg-slate-50 text-slate-500 border-slate-200 hover:border-slate-300'}`}
                                    >
                                        {m}
                                        {volMethod === m && <Activity size={12}/>}
                                    </button>
                                )
                            })}
                        </div>
                     </div>

                     {/* Product / Date from DB */}
                     <div className="bg-white p-4 rounded-lg shadow-md border border-slate-200">
                        <h3 className="font-bold text-[#000066] mb-3 flex items-center gap-2 text-sm uppercase">
                            <Database size={14}/> CFFEX Surface DB
                        </h3>
                        <div className="space-y-3">
                            <div>
                              <div className="text-[10px] font-bold text-slate-400 uppercase mb-1">Product</div>
                              <div className="flex flex-wrap gap-1">
                                {(['HO','IO','MO'] as ProductCode[]).map(p => (
                                  <button key={p} onClick={() => setProduct(p)}
                                    className={`px-2 py-1 text-[10px] font-bold rounded border ${product===p ? 'bg-[#000066] text-white border-[#000066]' : 'bg-slate-50 text-slate-500 border-slate-200'}`}>
                                    {PRODUCT_LABEL[p]}
                                  </button>
                                ))}
                              </div>
                            </div>
                            <div>
                              <div className="text-[10px] font-bold text-slate-400 uppercase mb-1">Surface Side</div>
                              <div className="grid grid-cols-3 gap-1">
                                {([
                                  ['otm', 'OTM', '虚值混合', 'bg-[#FFF100] text-[#000066] border-[#000066]'],
                                  ['call', 'Call', '仅认购', 'bg-[#000066] text-white border-[#000066]'],
                                  ['put', 'Put', '仅认沽', 'bg-[#D20A10] text-white border-[#D20A10]'],
                                ] as [SurfaceSide, string, string, string][]).map(([id, label, hint, active]) => (
                                  <button key={id} onClick={() => setSurfaceSide(id)}
                                    title={hint}
                                    className={`px-1.5 py-1.5 rounded border text-center transition ${
                                      surfaceSide === id
                                        ? active
                                        : 'bg-slate-50 text-slate-500 border-slate-200 hover:border-slate-300'
                                    }`}>
                                    <div className="text-[11px] font-bold leading-none">{label}</div>
                                    <div className={`text-[8px] mt-0.5 ${surfaceSide===id ? 'opacity-90' : 'text-slate-400'}`}>{hint}</div>
                                  </button>
                                ))}
                              </div>
                              <div className="mt-1.5 text-[9px] text-slate-400 leading-snug">
                                切换后重新加载该侧 JW-SVI 切片与 IV 矩阵；图上散点为对应 Call/Put 市价 IV。
                              </div>
                            </div>
                            <div>
                              <div className="text-[10px] font-bold text-slate-400 uppercase mb-1">Trade Date</div>
                              <select
                                className="w-full text-xs border border-slate-200 rounded px-2 py-1.5 font-mono"
                                value={tradeDate}
                                onChange={e => setTradeDate(e.target.value)}
                              >
                                {availableDates.slice().reverse().map(d => (
                                  <option key={d} value={d}>{d}</option>
                                ))}
                              </select>
                            </div>
                            {surfaceMeta && (
                              <div className="text-[10px] text-slate-500 space-y-1">
                                <div className="flex justify-between">
                                  <span>Side</span>
                                  <span className="font-mono font-bold uppercase">{surfaceMeta.side ?? surfaceSide}</span>
                                </div>
                                <div className="flex justify-between"><span>Slices</span><span className="font-mono font-bold">{surfaceMeta.n_slices}</span></div>
                                <div className="flex justify-between"><span>IV quotes</span><span className="font-mono font-bold">{surfaceMeta.n_iv}</span></div>
                                <div className="flex justify-between"><span>ATM IV (near)</span><span className="font-mono font-bold">{(100*(surfaceMeta.slices[0]?.atm_iv ?? 0)).toFixed(1)}%</span></div>
                                {surfaceMeta.rate_code && (
                                  <div className="flex justify-between">
                                    <span>r ({surfaceMeta.rate_code})</span>
                                    <span className="font-mono font-bold">{(100*(surfaceMeta.r ?? 0)).toFixed(3)}%</span>
                                  </div>
                                )}
                                {surfaceMeta.matrix && (
                                  <div className="flex justify-between">
                                    <span>IV matrix</span>
                                    <span className="font-mono font-bold">
                                      {surfaceMeta.matrix.n_rows}×{surfaceMeta.matrix.n_cols}
                                    </span>
                                  </div>
                                )}
                              </div>
                            )}
                            {surfaceLoading && <div className="text-[10px] text-slate-400">Loading surface…</div>}
                            {apiError && <div className="text-[10px] text-[#D20A10] break-all">{apiError}</div>}
                        </div>
                     </div>

                     {/* 2. Surface Info (Dynamic Formulas) */}
                     <div className="bg-white p-6 rounded-lg shadow-md border border-slate-200">
                        <h3 className="font-bold text-[#000066] mb-4 flex items-center gap-2"><Grid size={18}/> Surface Info</h3>
                        
                        <div className="mb-4">
                            <div className="text-xs font-bold text-slate-400 uppercase mb-1">Model Logic</div>
                            <div className="font-serif italic text-slate-700 bg-slate-50 p-2 rounded border border-slate-200 text-center">
                                {volMethod === 'JW SVI' && (
                                    <div className="flex flex-col">
                                        <span className="text-[10px] text-slate-400 not-italic font-sans mb-1">Gatheral–Jacquier JW</span>
                                        <span className="text-xs">v, ψ, p, c, ṽ → raw SVI</span>
                                    </div>
                                )}
                                {volMethod === 'Cubic Spline' && (
                                    <span>σ(k, t) = Spline(k)</span>
                                )}
                                {volMethod === 'Local Volatility' && (
                                    <div className="flex flex-col">
                                        <span className="text-[10px] text-slate-400 not-italic font-sans mb-1">Dupire's Equation</span>
                                        <span>σ_loc² = (∂C/∂T) / [0.5 K² (∂²C/∂K²)]</span>
                                    </div>
                                )}
                                {volMethod === 'Stochastic Volatility' && (
                                    <div className="flex flex-col">
                                        <span className="text-[10px] text-slate-400 not-italic font-sans mb-1">Heston Dynamics</span>
                                        <span>dS = μSdt + √v SdW_s</span>
                                        <span>dv = κ(θ - v)dt + ξ√v dW_v</span>
                                    </div>
                                )}
                            </div>
                        </div>

                        <p className="text-xs text-slate-500 leading-relaxed">
                            {volMethod === 'JW SVI' && "Fits raw SVI per expiry from market IV (Black-76 vs matching IH/IF/IM futures), stores JW parameters (v, ψ, p, c, ṽ), interpolates total variance across maturities."}
                            {volMethod === 'Cubic Spline' && "Constructs a smooth volatility surface ensuring differentiability across strikes using cubic spline interpolation on implied variance slices."}
                            {volMethod === 'Local Volatility' && "Calibrates the instantaneous volatility surface consistent with European vanilla prices, enabling accurate pricing of path-dependent barriers."}
                            {volMethod === 'Stochastic Volatility' && "Models volatility as a random process with mean reversion (Kappa) and vol-of-vol (Xi) to capture heavy tails and smile dynamics."}
                        </p>

                        {volMethod === 'JW SVI' && (
                          <div className="mt-3">
                            <JwParamPanel base={jwBase} delta={jwDelta} onChange={setJwDelta} />
                            {surfaceMeta?.slices[0] && (
                              <div className="mt-2 text-[10px] font-mono text-slate-500">
                                rmse={surfaceMeta.slices[0].rmse.toFixed(5)} (calibrated)
                              </div>
                            )}
                          </div>
                        )}
                     </div>

                     {/* 3. Underlying Info */}
                     <div className="bg-white p-4 rounded-lg shadow-md border border-slate-200">
                        <h3 className="font-bold text-[#000066] mb-3 flex items-center gap-2 text-sm uppercase">
                            <Database size={14}/> Underlying Info
                        </h3>
                        
                        <div className="space-y-3">
                            <div className="flex justify-between items-center border-b border-slate-100 pb-2">
                                <span className="text-xs font-bold text-slate-500">Asset</span>
                                <div className="flex items-center gap-1">
                                    <Globe size={12} className="text-slate-400"/>
                                    <span className="text-sm font-bold text-slate-700">{PRODUCT_LABEL[product]}</span>
                                </div>
                            </div>
                            <div className="flex justify-between items-center border-b border-slate-100 pb-2">
                                <span className="text-xs font-bold text-slate-500">Forward Proxy</span>
                                <span className="text-sm font-mono font-bold text-[#000066]">{spotPrice.toFixed(2)}</span>
                            </div>
                            <div className="flex justify-between items-center">
                                <span className="text-xs font-bold text-slate-500">Data Source</span>
                                <div className={`flex items-center gap-1 px-2 py-0.5 rounded border ${apiStatus==='live' ? 'bg-[#000066]/5 text-[#000066] border-[#000066]/20' : 'bg-[#FFF100]/40 text-[#000066] border-[#000066]/20'}`}>
                                    <Server size={10}/>
                                    <span className="text-[10px] font-bold">{apiStatus==='live' ? 'Wind SQLite API' : apiStatus==='loading' ? 'Connecting…' : 'Offline fallback'}</span>
                                </div>
                            </div>
                        </div>
                     </div>

                </div>
            </div>
        </div>
        
        {/* Heavy data tabs: mount only when selected to prevent Cloud Run 429 stampede */}
        {activeTab === ActiveTab.MARKET && (
            <DashboardLayout
              product={product}
              tradeDate={tradeDate}
              onProductChange={setProduct}
              onStrikePick={(p) => {
                const pct = p.strikePct;
                setBarrierFill({
                  ko: pct,
                  ki: Math.min(pct, 0.95),
                  barrier: pct,
                  strike: pct,
                });
                setActiveTab(ActiveTab.EXOTIC);
              }}
            />
        )}

        {activeTab === ActiveTab.CARRY && <CarryView />}

        {activeTab === ActiveTab.QIS && <QisView />}

        {activeTab === ActiveTab.EVENT_DRIVEN && <EventDrivenStudyView />}

        {activeTab === ActiveTab.RESEARCH && (
             <BoosterResearch 
                volModel={volModel}
                volMethod={volMethod}
                onMethodChange={setVolMethod}
                jwBase={jwBase}
                jwDelta={jwDelta}
                onJwDeltaChange={setJwDelta}
             />
        )}

      </main>
    </div>
  );
};

export default App;
