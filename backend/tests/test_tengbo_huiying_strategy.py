"""Smoke tests for 腾波慧盈 QIS engine."""
from __future__ import annotations

import pytest

from engine.tengbo_huiying.strategy import run_tengbo_huiying


def test_tengbo_cohort_no_option():
    payload = run_tengbo_huiying(
        {
            "mode": "cohort",
            "enable_option": False,
            "enable_take_profit": False,
            "start": "2024-01-02",
            "end": "2024-12-31",
            "tenure_days": 120,
        }
    )
    assert payload["strategy_id"] == "tengbo_huiying"
    assert payload["nav"]
    assert payload["metrics"]["max"]["n_days"] >= 20
    assert payload["tengbo"]["mode"] == "cohort"


def test_tengbo_book_with_option():
    payload = run_tengbo_huiying(
        {
            "mode": "book",
            "enable_option": True,
            "enable_take_profit": True,
            "start": "2023-01-03",
            "end": "2024-06-28",
            "tenure_days": 180,
            "book_launch_step": 63,
            "book_max_cohorts": 4,
        }
    )
    assert payload["strategy_id"] == "tengbo_huiying"
    assert payload["summary"]["n_cohorts"] >= 1
    assert "attribution" in payload["tengbo"]
