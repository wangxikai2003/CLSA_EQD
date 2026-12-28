"""Universe cascade: EQUITY/COMMODITY/FX → market → INDEX/SINGLE_STOCK."""
from __future__ import annotations


def test_registry_asset_class_cascade():
    from config.universe_registry import load_registry

    load_registry.cache_clear()
    reg = load_registry()
    assert "EQUITY" in reg["tree"]
    assert "FX" in reg["tree"]
    assert "COMMODITY" in reg["asset_classes"]

    eq = reg["tree"]["EQUITY"]
    assert "US" in eq
    assert "INDEX" in eq["US"]
    assert "SINGLE_STOCK" in eq["US"]
    assert any(t["symbol"] == "SPX" for t in eq["US"]["INDEX"])
    assert any(t["symbol"].endswith(".US") for t in eq["US"]["SINGLE_STOCK"])

    cmd = reg["tree"]["COMMODITY"]
    assert "CN" in cmd and "US" in cmd
    assert "FUTURE" in cmd["CN"] and "FUTURE" in cmd["US"]
    assert any(t["symbol"] == "AU" and t["name"] == "黄金" for t in cmd["CN"]["FUTURE"])
    assert any(t["symbol"] == "GC" for t in cmd["US"]["FUTURE"])
    au = next(t for t in reg["targets"] if t["symbol"] == "AU")
    assert au["asset_class"] == "COMMODITY"
    assert au["instrument"] == "FUTURE"
    assert au["market"] == "CN"
    assert "pairwise_corr" in au["capabilities"]
    assert "implied_crp" not in au["capabilities"]
    preset = next(p for p in reg["presets"] if p["id"] == "Commodities")
    assert "AU" in preset["symbols"] and "GC" in preset["symbols"]

    # No legacy EQUITY bucket under markets
    for market in eq.values():
        assert "EQUITY" not in market

    fx = reg["tree"]["FX"]
    assert fx
    # FX leaves live under instrument kind FX
    flat = [t for m in fx.values() for kinds in m.values() for t in kinds]
    assert any("/" in t["symbol"] for t in flat)

    for t in reg["targets"]:
        if t["asset_class"] == "EQUITY" and t["instrument"] == "INDEX":
            assert "." not in t["symbol"] and "/" not in t["symbol"]
        if t["instrument"] == "SINGLE_STOCK":
            assert t["asset_class"] == "EQUITY"
        if t["instrument"] == "FUTURE":
            assert t["asset_class"] == "COMMODITY"
