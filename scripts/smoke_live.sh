#!/usr/bin/env bash
# Probe a running CLSA_EQD (Cloud Run URL or revision tag URL).
# Exit 0 only when Corr, Yield, Exotic, QIS, and regime2 calendar-vol all respond.
set -euo pipefail

BASE="${1:-${SMOKE_BASE:-https://exotic-option-architect-peter-xikaiwang-ueoo2e3ouq-uw.a.run.app}}"
BASE="${BASE%/}"

curl_ok() {
  local path="$1"
  local url="${BASE}${path}"
  local code
  local attempt
  for attempt in 1 2 3 4 5 6; do
    # Vol RV / calendar cold starts often need >120s on a fresh revision.
    local max_t=120
    case "$path" in
      */qis/backtest/*) max_t=300 ;;
    esac
    # Prefer HTTP/1.1: Cloud Run + long QIS responses occasionally trip curl HTTP/2 framing errors.
    # Discard partial bodies (curl 18) so JSON checks never see truncated 200s.
    : > /tmp/clsa_smoke_body
    code="$(curl -sS --http1.1 --fail-with-body -o /tmp/clsa_smoke_body -w '%{http_code}' --max-time "$max_t" "$url" || true)"
    if [[ "$code" == "200" ]]; then
      if python3 -c 'import json; json.load(open("/tmp/clsa_smoke_body"))' 2>/dev/null; then
        echo "OK  $path"
        return 0
      fi
      echo "WAIT $path -> 200 but truncated/invalid JSON (attempt $attempt)"
    else
      echo "WAIT $path -> ${code:-curl-fail} (attempt $attempt, max-time=${max_t}s)"
    fi
    sleep $((attempt * 3))
  done
  echo "FAIL $path -> ${code:-curl-fail}"
  head -c 300 /tmp/clsa_smoke_body 2>/dev/null || true
  echo
  return 1
}

echo "==> smoke $BASE"
curl_ok "/api/v1/correlation/universe"
curl_ok "/api/v1/correlation/implied-crp/meta?basket=NDX"
curl_ok "/api/v1/correlation/implied-crp/series?tenor_days=30&mny=1&variant=clean&basket=NDX"
curl_ok "/api/v1/correlation/implied-crp/surface?variant=clean&metric=rho_imp&basket=NDX"
curl_ok "/api/v1/correlation/implied-crp/meta?basket=SPX"
curl_ok "/api/v1/correlation/implied-crp/surface?variant=clean&metric=crp&basket=SPX"
curl_ok "/api/v1/market/yield-curve?market=CN&history=1W"
curl_ok "/api/v1/exotic/presets"
curl_ok "/api/v1/qis/strategies"
curl_ok "/api/v1/qis/backtest/equity_3_6_calendar_vol_300?signal_mode=regime2"
python3 - "$BASE" <<'PY'
import json, sys
body = open("/tmp/clsa_smoke_body").read()
data = json.loads(body)
mode = (data.get("params") or {}).get("signal_mode")
if mode != "regime2":
    sys.exit(f"regime2 backtest params.signal_mode={mode!r}")
print("OK  regime2 signal_mode")
PY
# Cold start may be slow on first miss; accept cached or live payload.
curl_ok "/api/v1/qis/backtest/csi300_vol_rv?tilt=balanced&universe=300"
python3 - "$BASE" <<'PY'
import json, sys
body = open("/tmp/clsa_smoke_body").read()
data = json.loads(body)
if data.get("strategy_id") != "csi300_vol_rv":
    sys.exit(f"vol_rv strategy_id={data.get('strategy_id')!r}")
if "ablation" not in data:
    sys.exit("vol_rv missing ablation")
print("OK  csi300_vol_rv balanced u=300")
PY
# AU/SC smoke without ablation to keep cold-start under memory/time budget.
curl_ok "/api/v1/qis/backtest/csi300_vol_rv?tilt=balanced&universe=AU&ablation=false"
python3 - "$BASE" <<'PY'
import json, sys
body = open("/tmp/clsa_smoke_body").read()
data = json.loads(body)
u = (data.get("params") or {}).get("universe")
if u != "AU":
    sys.exit(f"vol_rv AU universe={u!r}")
print("OK  csi300_vol_rv balanced u=AU")
PY
curl_ok "/api/v1/qis/backtest/csi300_vol_rv?tilt=balanced&universe=SC&ablation=false"
python3 - "$BASE" <<'PY'
import json, sys
body = open("/tmp/clsa_smoke_body").read()
data = json.loads(body)
u = (data.get("params") or {}).get("universe")
if u != "SC":
    sys.exit(f"vol_rv SC universe={u!r}")
print("OK  csi300_vol_rv balanced u=SC")
PY
# Overseas Vol RV (COMEX GC / NYMEX CL / CME ES — hedge=ES fut).
for u in GC CL ES; do
  curl_ok "/api/v1/qis/backtest/csi300_vol_rv?tilt=balanced&universe=${u}&ablation=false"
  EXPECT_U="$u" python3 - <<'PY'
import json, os, sys
body = open("/tmp/clsa_smoke_body").read()
data = json.loads(body)
got = (data.get("params") or {}).get("universe")
exp = os.environ["EXPECT_U"]
if got != exp:
    sys.exit(f"vol_rv {exp} universe={got!r}")
print(f"OK  csi300_vol_rv balanced u={exp}")
PY
done
# HOM catalog defaults + one Long Skew backtest (cached or live).
curl_ok "/api/v1/qis/strategies"
python3 - <<'PY'
import json, sys
data = json.loads(open("/tmp/clsa_smoke_body").read())
by_id = {s.get("id"): s for s in data.get("strategies") or []}
if "qis_long_skew" not in by_id:
    sys.exit(f"qis_long_skew missing from strategies: {sorted(by_id)}")
kc = by_id.get("qis_kurt_corr_var_rv") or {}
defaults = kc.get("defaults") or {}
if float(defaults.get("min_moneyness") or 0) != 0.85 or float(defaults.get("max_moneyness") or 0) != 1.15:
    sys.exit(f"kurt-corr default wings={defaults.get('min_moneyness')}-{defaults.get('max_moneyness')}")
print("OK  HOM catalog qis_long_skew + kurt-corr 0.85-1.15")
PY
curl_ok "/api/v1/qis/backtest/qis_long_skew?universe=300"
python3 - <<'PY'
import json, sys
data = json.loads(open("/tmp/clsa_smoke_body").read())
if data.get("strategy_id") != "qis_long_skew":
    sys.exit(f"hom strategy_id={data.get('strategy_id')!r}")
print("OK  qis_long_skew universe=300")
PY
# Catalog only — full basket backtest may cold-run multiple calendar legs.
curl_ok "/api/v1/qis/strategies"
python3 - <<'PY'
import json, sys
data = json.loads(open("/tmp/clsa_smoke_body").read())
ids = {s.get("id") for s in data.get("strategies") or []}
if "qis_basket" not in ids:
    sys.exit(f"qis_basket missing from strategies: {sorted(ids)}")
if "csi300_vol_rv_otm4" not in ids:
    sys.exit(f"csi300_vol_rv_otm4 missing from strategies: {sorted(ids)}")
if "qis_call_skew" not in ids:
    sys.exit(f"qis_call_skew missing from strategies: {sorted(ids)}")
print("OK  qis_basket + csi300_vol_rv_otm4 + qis_call_skew catalog")
PY
# US equity options (GCS research OPRA; presence check only — no EOD download).
curl_ok "/api/v1/us-options/universes"
python3 - <<'PY'
import json, sys
data = json.loads(open("/tmp/clsa_smoke_body").read())
rows = data.get("universes") or []
ids = {u.get("id") for u in rows}
if "ndx30" not in ids or "us_index" not in ids:
    sys.exit(f"us-options universes missing ndx30/us_index: {sorted(ids)}")
if not all(u.get("available") for u in rows if u.get("id") in ("ndx30", "us_index")):
    sys.exit(f"us-options universes not available: {rows}")
print("OK  us-options universes ndx30+us_index")
PY
echo "==> smoke passed"
