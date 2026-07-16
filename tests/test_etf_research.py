from __future__ import annotations

import copy
import contextlib
import io
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".agents" / "skills" / "etf-research" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from etf_core import (  # noqa: E402
    SCORE_WEIGHTS,
    ScenarioInput,
    base_snapshot,
    comparable,
    compute_lookthrough,
    coverage_confidence,
    derive_action,
    diff_snapshots,
    maximum_drawdown,
    risk_metrics,
    scenario_return,
    score_snapshot,
)
from etf_research import (  # noqa: E402
    _calculate_scenarios,
    _comparison_report,
    _effective_lookthrough,
    _reconcile_cross_source_fields,
    build_index_snapshot,
    looks_like_index_identifier,
    merge_overlay,
    main,
    render_index_report,
    render_report,
    validate_index_snapshot,
    validate_snapshot,
)
from index_core import base_index_snapshot, diff_index_snapshots, rank_related_etfs  # noqa: E402
from source_policy import verified_primary_source  # noqa: E402
from providers import _expense_decimal, _instrument_scope, _iso_date, detect_market, yfinance_symbol  # noqa: E402


FIXTURES = ROOT / "tests" / "fixtures"


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def prepared_snapshot(name: str = "us_equity_official.json") -> dict:
    official = fixture(name)
    market = "US" if name.startswith("us_") else "HK" if name.startswith("hk_") else "CN"
    snapshot = base_snapshot("FIX", market, "CNY")
    merge_overlay(snapshot, official)
    snapshot["hard_gates"]["missing_primary_source"] = not any(
        source.get("tier") == "primary" for source in snapshot["sources"]
    ) or not snapshot["index_methodology"].get("methodology_transparent")
    _effective_lookthrough(snapshot)
    _calculate_scenarios(snapshot)
    snapshot["hard_gates"]["excessive_premium"] = bool(
        (snapshot.get("implementation", {}).get("premium_discount") or 0) > 0.01
    )
    snapshot["score"] = score_snapshot(snapshot)
    snapshot["action"] = derive_action(snapshot)
    return snapshot


class LookthroughTests(unittest.TestCase):
    def test_negative_earnings_are_included(self) -> None:
        result = compute_lookthrough(
            [
                {"weight": 0.5, "price": 10, "eps": 2},
                {"weight": 0.5, "price": 10, "eps": -1},
            ]
        )
        self.assertAlmostEqual(result["earnings_yield"], 0.05)
        self.assertAlmostEqual(result["aggregate_pe"], 20.0)

    def test_missing_metric_preserves_coverage(self) -> None:
        result = compute_lookthrough(
            [
                {"weight": 0.6, "earnings_yield": 0.05},
                {"weight": 0.4},
            ]
        )
        self.assertAlmostEqual(result["metric_coverage"]["earnings_yield"], 0.6)

    def test_growth_uses_weighted_median(self) -> None:
        result = compute_lookthrough(
            [
                {"weight": 0.6, "earnings_growth": 0.05},
                {"weight": 0.3, "earnings_growth": 0.10},
                {"weight": 0.1, "earnings_growth": 3.0},
            ]
        )
        self.assertAlmostEqual(result["earnings_growth"], 0.05)


class ScenarioAndActionTests(unittest.TestCase):
    def test_scenario_compounds_and_calculates_margin(self) -> None:
        result = scenario_return(
            current_price=100,
            current_multiple=10,
            scenario=ScenarioInput(
                name="base",
                earnings_growth=0.06,
                target_multiple=15,
                dividend_yield=0.02,
                expense_ratio=0.001,
                tracking_drag=0.001,
            ),
        )
        self.assertAlmostEqual(result["fair_price_today"], 150)
        self.assertAlmostEqual(result["safety_margin"], 1 / 3)
        self.assertGreater(result["expected_return_annualized"], 0.10)
        self.assertIn("valuation_change_annualized", result["factor_contributions"])

    def test_cny_return_and_action_bands_are_exposed_when_supported(self) -> None:
        snapshot = prepared_snapshot()
        base = snapshot["valuation"]["scenarios"]["base"]
        self.assertAlmostEqual(base["expected_return_cny_annualized"], base["expected_return_annualized"])
        self.assertIsNotNone(snapshot["action"]["price_band"]["trial_max_local"])
        self.assertIsNotNone(snapshot["action"]["price_band"]["trial_max_cny"])

    def test_invalid_compound_inputs_fail(self) -> None:
        with self.assertRaises(ValueError):
            scenario_return(
                current_price=100,
                current_multiple=10,
                scenario=ScenarioInput("bad", -1.1, 10, 0.0, 0.0, 0.0),
            )

    def test_action_thresholds(self) -> None:
        snapshot = prepared_snapshot()
        snapshot["confidence"]["valuation"] = "high"
        snapshot["hard_gates"]["missing_primary_source"] = False
        snapshot["valuation"]["scenarios"]["base"].update(
            {"expected_return_annualized": 0.12, "safety_margin": 0.25}
        )
        self.assertEqual(derive_action(snapshot)["rating"], "trial")
        snapshot["valuation"]["scenarios"]["base"]["safety_margin"] = 0.31
        self.assertEqual(derive_action(snapshot)["rating"], "accumulate")
        snapshot["valuation"]["scenarios"]["base"]["expected_return_annualized"] = 0.09
        self.assertEqual(derive_action(snapshot)["rating"], "watch")

    def test_low_coverage_caps_action(self) -> None:
        snapshot = prepared_snapshot("incomplete_official.json")
        self.assertEqual(snapshot["confidence"]["valuation"], "low")
        self.assertEqual(snapshot["action"]["rating"], "watch")

    def test_severe_tracking_error_caps_action(self) -> None:
        snapshot = prepared_snapshot()
        snapshot["confidence"]["valuation"] = "high"
        snapshot["hard_gates"].update({"missing_primary_source": False, "severe_tracking_anomaly": True})
        snapshot["valuation"]["scenarios"]["base"].update(
            {"expected_return_annualized": 0.12, "safety_margin": 0.31}
        )
        action = derive_action(snapshot)
        self.assertEqual(action["rating"], "watch")
        self.assertIsNone(action["price_band"]["trial_max_local"])

    def test_premium_above_one_percent_caps_action_and_price_band(self) -> None:
        snapshot = prepared_snapshot()
        snapshot["confidence"]["valuation"] = "high"
        snapshot["hard_gates"].update(
            {"missing_primary_source": False, "excessive_premium": True}
        )
        snapshot["implementation"]["premium_discount"] = 0.0373
        snapshot["valuation"]["scenarios"]["base"].update(
            {"expected_return_annualized": 0.12, "safety_margin": 0.31}
        )
        action = derive_action(snapshot)
        snapshot["action"] = action
        self.assertEqual(action["rating"], "watch")
        self.assertIn("溢价", action["reason"])
        self.assertIsNone(action["price_band"]["trial_max_local"])
        self.assertTrue(validate_snapshot(snapshot)["valid"])


class RiskAndScoringTests(unittest.TestCase):
    def test_drawdown(self) -> None:
        self.assertAlmostEqual(maximum_drawdown([100, 120, 60, 90]), -0.5)

    def test_risk_and_tracking(self) -> None:
        prices = [100 + math.sin(i / 5) * 2 + i * 0.1 for i in range(300)]
        benchmark = [100 + math.sin(i / 5) * 1.9 + i * 0.1 for i in range(300)]
        result = risk_metrics(prices, benchmark)
        self.assertIsNotNone(result["annualized_volatility"])
        self.assertIsNotNone(result["tracking_error"])
        self.assertGreaterEqual(result["tracking_error"], 0)

    def test_score_weights_and_range(self) -> None:
        snapshot = prepared_snapshot()
        score = score_snapshot(snapshot)
        self.assertEqual(sum(SCORE_WEIGHTS.values()), 100)
        self.assertGreaterEqual(score["total"], 0)
        self.assertLessEqual(score["total"], 100)

    def test_missing_inputs_do_not_receive_neutral_credit(self) -> None:
        snapshot = base_snapshot("EMPTY", "US", "CNY")
        score = score_snapshot(snapshot)
        self.assertLess(score["total"], 10)
        self.assertEqual(score["dimensions"]["valuation_expected_return"], 0)


class ProviderAndSchemaTests(unittest.TestCase):
    def test_market_detection_and_symbols(self) -> None:
        self.assertEqual(detect_market("VOO"), "US")
        self.assertEqual(detect_market("2800.HK"), "HK")
        self.assertEqual(detect_market("510300"), "CN")
        self.assertEqual(yfinance_symbol("510300", "CN"), "510300.SS")
        self.assertEqual(yfinance_symbol("159915", "CN"), "159915.SZ")

    def test_yahoo_expense_units(self) -> None:
        self.assertAlmostEqual(_expense_decimal(0.03), 0.0003)
        self.assertAlmostEqual(_expense_decimal(0.0003), 0.0003)

    def test_epoch_inception_date_is_normalized(self) -> None:
        self.assertEqual(_iso_date(974073600), "2000-11-13")
        self.assertEqual(_iso_date("2010-01-04T00:00:00Z"), "2010-01-04")

    def test_scope_rejects_stocks_and_nonstandard_leverage_names(self) -> None:
        self.assertTrue(_instrument_scope("EQUITY", "Apple Inc.", "")["out_of_scope"])
        self.assertTrue(_instrument_scope("ETF", "GraniteShares 1.5x Long COIN Daily ETF", "")["out_of_scope"])
        self.assertTrue(_instrument_scope("ETF", "Example Bear ETF", "")["out_of_scope"])
        self.assertFalse(_instrument_scope("ETF", "Vanguard S&P 500 ETF", "Large Blend")["out_of_scope"])

    def test_report_renders_without_tokens(self) -> None:
        report = render_report(prepared_snapshot())
        self.assertIn("ETF研究报告", report)
        self.assertNotIn("{{", report)

    def test_schema_validation(self) -> None:
        verdict = validate_snapshot(prepared_snapshot())
        self.assertTrue(verdict["valid"], verdict["errors"])

    def test_missing_income_fails_schema(self) -> None:
        snapshot = prepared_snapshot()
        del snapshot["income"]
        verdict = validate_snapshot(snapshot)
        self.assertFalse(verdict["valid"])

    def test_overlay_records_unexplained_critical_conflict(self) -> None:
        snapshot = base_snapshot("FIX", "US", "CNY")
        snapshot["product"]["aum"] = 100
        snapshot["sources"] = [{"name": "A", "tier": "aggregator", "url": "https://a.test", "retrieved_at": "2026-07-15", "fields": ["aum"]}]
        merge_overlay(
            snapshot,
            {
                "product": {"aum": 80},
                "sources": [{"name": "B", "tier": "primary", "url": "https://b.test", "retrieved_at": "2026-07-15", "fields": ["product", "methodology"]}],
            },
        )
        self.assertEqual(snapshot["product"]["aum"], 80)
        self.assertEqual(len(snapshot["audit"]["field_conflicts"]), 1)
        self.assertFalse(validate_snapshot(snapshot)["valid"])

    def test_conflict_threshold_uses_source_a_as_baseline(self) -> None:
        snapshot = base_snapshot("FIX", "US", "CNY")
        snapshot["market"]["price"] = 100
        snapshot["sources"] = [{"name": "A", "tier": "aggregator", "url": "https://a.test", "retrieved_at": "2026-07-15", "fields": ["price"]}]
        merge_overlay(
            snapshot,
            {
                "market": {"price": 101.005},
                "sources": [{"name": "B", "tier": "aggregator", "url": "https://b.test", "retrieved_at": "2026-07-15", "fields": ["price"]}],
            },
        )
        self.assertEqual(len(snapshot["audit"]["field_conflicts"]), 1)

    def test_later_nav_source_reconciles_stale_warning_and_premium(self) -> None:
        snapshot = base_snapshot("FIX", "CN", "CNY")
        snapshot["market"].update({"nav": 100, "premium_discount": 0.01})
        snapshot["audit"]["warnings"] = ["NAV is unavailable from Yahoo Finance."]
        _reconcile_cross_source_fields(snapshot)
        self.assertEqual(snapshot["implementation"]["premium_discount"], 0.01)
        self.assertEqual(snapshot["audit"]["warnings"], [])

    def test_official_premium_is_not_overwritten_by_market_derivation(self) -> None:
        snapshot = base_snapshot("FIX", "US", "CNY")
        snapshot["market"]["premium_discount"] = 0.004
        snapshot["implementation"]["premium_discount"] = 0.0001
        _reconcile_cross_source_fields(snapshot)
        self.assertEqual(snapshot["implementation"]["premium_discount"], 0.0001)

    def test_unexplained_conflict_fails(self) -> None:
        snapshot = prepared_snapshot()
        snapshot["audit"]["field_conflicts"] = [
            {"field": "aum", "difference_ratio": 0.02}
        ]
        verdict = validate_snapshot(snapshot)
        self.assertFalse(verdict["valid"])

    def test_arbitrary_domain_cannot_self_declare_primary(self) -> None:
        evil = {
            "name": "Fake issuer",
            "tier": "primary",
            "url": "https://evil.test/factsheet.pdf",
            "retrieved_at": "2026-07-16",
            "fields": ["product", "fee", "benchmark index", "methodology"],
        }
        self.assertFalse(verified_primary_source(evil))
        snapshot = prepared_snapshot()
        snapshot["sources"] = [evil]
        snapshot["hard_gates"]["missing_primary_source"] = True
        snapshot["action"] = derive_action(snapshot)
        verdict = validate_snapshot(snapshot)
        self.assertFalse(verdict["valid"])
        self.assertTrue(any("unrecognized official" in item for item in verdict["errors"]))


class ComparisonAndUpdateTests(unittest.TestCase):
    def test_same_benchmark_is_comparable(self) -> None:
        one = prepared_snapshot()
        two = copy.deepcopy(one)
        two["metadata"]["ticker"] = "FIX2"
        self.assertTrue(comparable([one, two])[0])

    def test_different_objectives_have_no_forced_winner(self) -> None:
        one = prepared_snapshot()
        two = prepared_snapshot("hk_equity_official.json")
        self.assertFalse(comparable([one, two])[0])

    def test_same_category_but_different_benchmarks_is_not_comparable(self) -> None:
        one = prepared_snapshot()
        two = copy.deepcopy(one)
        one["product"].update({"category": "Large Blend", "benchmark": "Index A"})
        two["product"].update({"category": "Large Blend", "benchmark": "Index B"})
        self.assertFalse(comparable([one, two])[0])

    def test_comparison_winner_cannot_bypass_hard_gates(self) -> None:
        eligible = prepared_snapshot()
        eligible["metadata"]["ticker"] = "ELIGIBLE"
        blocked = copy.deepcopy(eligible)
        blocked["metadata"]["ticker"] = "BLOCKED"
        blocked["score"]["total"] = 100
        blocked["confidence"]["valuation"] = "low"
        blocked["hard_gates"]["missing_primary_source"] = True
        report = _comparison_report([eligible, blocked])
        self.assertIn("**首选**：ELIGIBLE", report)

    def test_update_report_contains_drift_section(self) -> None:
        snapshot = prepared_snapshot()
        snapshot["update"] = {"status": "weakened", "label": "弱化", "reason": "test", "changes": {"score": {"old": 80, "new": 68, "delta": -12}}}
        report = render_report(snapshot)
        self.assertIn("本次更新与论文漂移", report)
        self.assertIn("弱化", report)


class IndexResearchTests(unittest.TestCase):
    def test_index_identifier_routes_931139(self) -> None:
        self.assertTrue(looks_like_index_identifier("931139"))
        self.assertTrue(looks_like_index_identifier("^GSPC"))
        self.assertFalse(looks_like_index_identifier("515650"))

    def test_index_research_recommends_exact_tracking_etf(self) -> None:
        snapshot = build_index_snapshot(
            "931139", "auto", "CNY", FIXTURES / "index_931139_official.json"
        )
        self.assertEqual(snapshot["instrument"]["type"], "equity_index")
        self.assertEqual(snapshot["etf_recommendation"]["preferred_code"], "515650")
        self.assertEqual(snapshot["confidence"]["valuation"], "medium")
        self.assertEqual(snapshot["action"]["rating"], "watch")
        self.assertTrue(validate_index_snapshot(snapshot)["valid"])

    def test_official_index_aggregate_survives_display_only_top_holdings(self) -> None:
        snapshot = base_index_snapshot("931139", "CN", "CNY")
        snapshot["holdings"].update(
            {
                "coverage": 1.0,
                "items": [{"code": "600519", "name": "贵州茅台", "weight": 0.1489}],
            }
        )
        snapshot["valuation"]["lookthrough"] = {
            "aggregate_pe": 16.18,
            "metric_coverage": {"earnings_yield": 0.80},
            "method": "official aggregate",
        }

        _effective_lookthrough(snapshot, "index")

        self.assertAlmostEqual(snapshot["valuation"]["lookthrough"]["aggregate_pe"], 16.18)
        self.assertAlmostEqual(snapshot["valuation"]["lookthrough"]["valuation_coverage"], 0.80)
        self.assertEqual(snapshot["confidence"]["valuation"], "medium")

        report = render_index_report(snapshot)
        self.assertIn("600519", report)

    def test_index_report_contains_separate_product_and_action_conclusions(self) -> None:
        snapshot = build_index_snapshot(
            "931139", "auto", "CNY", FIXTURES / "index_931139_official.json"
        )
        report = render_index_report(snapshot)
        self.assertIn("首选实现ETF", report)
        self.assertIn("515650", report)
        self.assertIn("不等于当前估值值得买入", report)
        self.assertNotIn("{{", report)

    def test_non_exact_or_unverified_etf_cannot_be_recommended(self) -> None:
        snapshot = base_index_snapshot("931139", "CN", "CNY")
        snapshot["related_etfs"] = [
            {
                "code": "BAD",
                "listed": True,
                "exact_benchmark": False,
                "benchmark_code": "OTHER",
                "instrument": {"type": "equity_etf", "leveraged": False, "inverse": False},
                "product": {"expense_ratio": 0.0001},
                "sources": [],
            }
        ]
        result = rank_related_etfs(snapshot)
        self.assertIsNone(result["preferred_code"])
        self.assertFalse(result["candidates"][0]["eligible"])

    def test_fake_primary_candidate_source_cannot_be_recommended(self) -> None:
        snapshot = base_index_snapshot("931139", "CN", "CNY")
        snapshot["index_profile"]["name"] = "Test Index"
        snapshot["related_etfs"] = [
            {
                "code": "FAKE",
                "listed": True,
                "exact_benchmark": True,
                "benchmark_code": "931139",
                "instrument": {"type": "equity_etf", "leveraged": False, "inverse": False},
                "product": {"expense_ratio": 0.001},
                "implementation": {},
                "sources": [
                    {
                        "name": "Fake issuer",
                        "tier": "primary",
                        "url": "https://evil.test/product",
                        "retrieved_at": "2026-07-16",
                        "fields": ["product", "benchmark index", "fee"],
                    }
                ],
            }
        ]
        result = rank_related_etfs(snapshot)
        self.assertIsNone(result["preferred_code"])
        self.assertFalse(result["candidates"][0]["eligible"])

    def test_index_premium_gate_blocks_buy_price_band(self) -> None:
        overlay = fixture("index_931139_official.json")
        overlay["related_etfs"][0]["implementation"]["premium_discount"] = 0.0373
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "index.json"
            path.write_text(json.dumps(overlay, ensure_ascii=False), encoding="utf-8")
            snapshot = build_index_snapshot("931139", "auto", "CNY", path)
        self.assertEqual(snapshot["action"]["rating"], "watch")
        self.assertIn("溢价", snapshot["action"]["reason"])
        self.assertIsNone(snapshot["action"]["price_band"]["trial_max_local"])
        self.assertTrue(validate_index_snapshot(snapshot)["valid"])

    def test_non_equity_index_overlay_is_rejected(self) -> None:
        overlay = fixture("index_931139_official.json")
        overlay["instrument"]["type"] = "bond_index"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bond.json"
            path.write_text(json.dumps(overlay, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(ValueError):
                build_index_snapshot("931139", "auto", "CNY", path)

    def test_index_validation_rejects_tampered_preferred_etf(self) -> None:
        snapshot = build_index_snapshot(
            "931139", "auto", "CNY", FIXTURES / "index_931139_official.json"
        )
        snapshot["etf_recommendation"]["preferred"]["eligible"] = False
        self.assertFalse(validate_index_snapshot(snapshot)["valid"])

    def test_low_index_coverage_cannot_expose_etf_price_band(self) -> None:
        snapshot = build_index_snapshot(
            "931139", "auto", "CNY", FIXTURES / "index_931139_official.json"
        )
        snapshot["valuation"]["lookthrough"]["valuation_coverage"] = 0.50
        snapshot["action"]["price_band"]["trial_max_local"] = 1.0
        self.assertFalse(validate_index_snapshot(snapshot)["valid"])

    def test_thesis_drift(self) -> None:
        old = prepared_snapshot()
        new = copy.deepcopy(old)
        new["score"]["total"] = old["score"]["total"] - 12
        self.assertEqual(diff_snapshots(old, new)["status"], "weakened")
        new["product"]["benchmark"] = "New Index"
        self.assertEqual(diff_snapshots(old, new)["status"], "invalidated")

    def test_index_thesis_drift_detects_premium_and_method_changes(self) -> None:
        old = build_index_snapshot(
            "931139", "auto", "CNY", FIXTURES / "index_931139_official.json"
        )
        new = copy.deepcopy(old)
        new["etf_recommendation"]["preferred"]["implementation"]["premium_discount"] = 0.02
        self.assertEqual(diff_index_snapshots(old, new)["status"], "weakened")
        changed = copy.deepcopy(old)
        changed["index_methodology"]["weighting"] = "equal weight"
        self.assertEqual(diff_index_snapshots(old, changed)["status"], "weakened")

    def test_update_command_supports_index_and_writes_index_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stdout(io.StringIO()):
                result = main(
                    [
                        "update",
                        "--ticker",
                        "931139",
                        "--instrument",
                        "index",
                        "--official-data",
                        str(FIXTURES / "index_931139_official.json"),
                        "--output-root",
                        tmp,
                    ]
                )
            self.assertEqual(result, 0)
            self.assertTrue(list((Path(tmp) / "data" / "snapshots" / "indices" / "931139").glob("*.json")))
            self.assertTrue(list((Path(tmp) / "reports" / "indices" / "931139").glob("*.md")))

    def test_invalid_index_is_validated_before_artifacts_are_written(self) -> None:
        overlay = fixture("index_931139_official.json")
        overlay["sources"][0]["url"] = "https://evil.test/index.pdf"
        with tempfile.TemporaryDirectory() as tmp:
            overlay_path = Path(tmp) / "invalid-index.json"
            overlay_path.write_text(json.dumps(overlay, ensure_ascii=False), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                result = main(
                    [
                        "index",
                        "--code",
                        "931139",
                        "--official-data",
                        str(overlay_path),
                        "--output-root",
                        tmp,
                    ]
                )
            self.assertEqual(result, 2)
            self.assertFalse((Path(tmp) / "data" / "snapshots" / "indices").exists())
            self.assertFalse((Path(tmp) / "reports" / "indices").exists())

    def test_cross_market_fixtures_prepare(self) -> None:
        for name in (
            "us_equity_official.json",
            "hk_equity_official.json",
            "cn_equity_official.json",
            "qdii_equity_official.json",
        ):
            snapshot = prepared_snapshot(name)
            self.assertTrue(validate_snapshot(snapshot)["valid"], name)


if __name__ == "__main__":
    unittest.main()
