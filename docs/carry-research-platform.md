# Carry research platform

Carry tab research surface for listed futures. QIS `cross_calendar_carry` is a separate backtest and is not this page.

## Definitions

Day count is ACT/365.25. Prices are listed-contract `close`. Continuous and c1 codes are excluded.

Positive implied carry means backwardation: the nearer contract is richer than the farther contract.

Annualised log slope:

```
IC(T1, T2) = ln(F(T1) / F(T2)) / ((T2 - T1) / 365.25)
```

Non-annualised price basis is a separate field:

```
basis = (F(T1) - F(T2)) / F(T1)
```

Consecutive carry uses adjacent listed contracts. Anchor carry uses the selected live anchor. A requested F1 anchor whose estimated DTE is below 5 calendar days is moved to the next eligible contract; the response reports the live anchor.

Fixed-pair relative return holds the same two contract codes from entry to exit:

```
R_relative = ln(F_ref,exit / F_ref,entry) - ln(F_tgt,exit / F_tgt,entry)
```

This is not long-futures roll yield. The older `/curve` and `/panel` fields `realised_carry` remain as aliases of this quantity.

Theoretical long roll yield under a frozen curve is approximated by the local consecutive log slope. It is a time-passage term, not a realised holding return.

Calendar spread:

```
CS = F_near - F_far
CS_log = ln(F_near / F_far)
P&L = q_near * M_near * dF_near - q_far * M_far * dF_far
```

Multipliers are code constants, not a contract-spec table.

Fixed-pair momentum compares the same two contract codes across the lookback. Constant-maturity momentum compares interpolated tenors. Dynamic F-rank momentum is not used for these research endpoints.

Expiry dates are estimated from `contract_ym`: third Friday for equity-index futures, month-end for the commodity contracts currently loaded. The source tables do not store last-trade dates. Every expiry is flagged `expiry_estimated`.

Constant-maturity prices are linearly interpolated in time-to-maturity between listed contracts. Tenors outside the listed curve are left blank and flagged. No extrapolation.

## Data available locally

- IF, IH, IM listed futures through the CFFEX sqlite.
- AU, CU, SC, GC, ES, CL listed futures where the corresponding sqlite has listed YYMM closes.
- CN index spot for IH/IF/IM ends earlier than the futures tape.
- SHIBOR and SOFR exist for later equity work.

## Unavailable in this release

- Actual last-trade, first-notice, and delivery dates.
- Dividend points or a dividend calendar.
- Commodity cash, inventory, storage, positioning reports, production.
- Seasonal adjustment. The old `deseasonalize` flag is still ignored and must not be shown as a working control.
- Fundamental driver regressions.
- Equity fair value and implied dividend.
- Full strategy backtests, walk-forward tests, and performance attribution.

IC, HSI, HHI, NQ, and HG remain pending because listed futures closes are not in the local research databases.

## API

Existing:

- `GET /api/v1/carry/universe`
- `GET /api/v1/carry/curve`
- `GET /api/v1/carry/panel`

Research sections:

- `GET /api/v1/carry/overview`
- `GET /api/v1/carry/research-curve`
- `GET /api/v1/carry/roll-yield`
- `GET /api/v1/carry/calendar-spread`
- `GET /api/v1/carry/momentum`

`/universe` reads latest dates and contract counts without loading full histories.
