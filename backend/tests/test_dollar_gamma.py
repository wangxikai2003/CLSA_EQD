"""Dollar gamma sign and strike aggregation."""
from engine.dollar_gamma import aggregate_rows, cash_gamma_1pct, signed_dollar_gamma


def test_call_positive_put_negative_same_magnitude():
    kw = dict(F=4000.0, K=4000.0, t=30 / 365, sigma=0.2, oi=10.0, r=0.02, multiplier=100.0)
    call = signed_dollar_gamma(cp="C", **kw)
    put = signed_dollar_gamma(cp="P", **kw)
    unit = cash_gamma_1pct(4000.0, 4000.0, 30 / 365, 0.2, 0.02, multiplier=100.0)
    assert call == unit * 10
    assert put == -unit * 10
    assert call > 0


def test_aggregate_net_by_strike():
    base = dict(forward=4000.0, ttm=0.1, iv=0.2, r=0.0, oi=5.0)
    out = aggregate_rows(
        [
            {**base, "expiry": "2026-11-20", "strike": 4000.0, "cp": "C"},
            {**base, "expiry": "2026-11-20", "strike": 4000.0, "cp": "P"},
            {**base, "expiry": "2026-12-18", "strike": 4000.0, "cp": "C", "iv": None, "oi": None},
            {**base, "expiry": "2026-12-18", "strike": 4100.0, "cp": "C", "oi": None},
        ],
        multiplier=100.0,
    )
    assert out["n_used"] == 2
    assert out["n_skipped_no_iv"] == 1
    assert out["n_skipped_no_oi"] == 1
    cell = out["cells"][0]
    assert cell["strike"] == 4000.0
    assert abs(cell["net"]) < 1e-6
    assert cell["call"] > 0 and cell["put"] < 0
    assert out["by_strike"][0]["net"] == cell["net"]
