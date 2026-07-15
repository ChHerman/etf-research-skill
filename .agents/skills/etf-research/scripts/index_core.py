"""Pure calculations for equity-index research and ETF implementation ranking."""

from __future__ import annotations

import math
from datetime import date
from typing import Any, Iterable, Mapping, Sequence

from etf_core import clamp, number


INDEX_SCHEMA_VERSION = "1.1"
INDEX_SCORE_WEIGHTS = {
    "valuation_expected_return": 30,
    "underlying_quality_growth": 25,
    "methodology_diversification": 25,
    "dividend_sustainability": 10,
    "transparency_structural_risk": 10,
}
ETF_IMPLEMENTATION_WEIGHTS = {
    "cost": 30,
    "tracking": 25,
    "liquidity": 20,
    "scale": 15,
    "structure_transparency": 10,
}


def _linear(value: Any, bad: float, good: float) -> float | None:
    raw = number(value)
    if raw is None or bad == good:
        return None
    return clamp((raw - bad) / (good - bad) * 100)


def _average(values: Iterable[float | None]) -> float:
    items = list(values)
    if not items:
        return 0.0
    clean = [float(item) if item is not None and math.isfinite(float(item)) else 0.0 for item in items]
    return sum(clean) / len(clean)


def _auditable_source(source: Mapping[str, Any]) -> bool:
    return bool(
        source.get("name")
        and str(source.get("url") or "").startswith(("https://", "http://"))
        and source.get("retrieved_at")
        and isinstance(source.get("fields"), list)
        and source.get("fields")
    )


def index_primary_evidence_complete(snapshot: Mapping[str, Any]) -> bool:
    primary = [
        source
        for source in snapshot.get("sources", [])
        if isinstance(source, Mapping)
        and source.get("tier") == "primary"
        and _auditable_source(source)
    ]
    fields = " ".join(
        str(field).lower() for source in primary for field in source.get("fields", [])
    )
    return bool(
        primary
        and any(token in fields for token in ("methodology", "index rules", "编制方案"))
        and any(token in fields for token in ("constituent", "holding", "成分", "valuation", "估值"))
        and snapshot.get("index_methodology", {}).get("methodology_transparent") is True
    )


def candidate_primary_evidence_complete(candidate: Mapping[str, Any]) -> bool:
    primary = [
        source
        for source in candidate.get("sources", [])
        if isinstance(source, Mapping)
        and source.get("tier") == "primary"
        and _auditable_source(source)
    ]
    fields = " ".join(
        str(field).lower() for source in primary for field in source.get("fields", [])
    )
    return bool(
        primary
        and any(token in fields for token in ("benchmark", "index", "标的指数"))
        and any(token in fields for token in ("fee", "expense", "费率", "product", "基金"))
    )


def base_index_snapshot(code: str, market: str, report_currency: str) -> dict[str, Any]:
    return {
        "schema_version": INDEX_SCHEMA_VERSION,
        "metadata": {
            "ticker": code,
            "identifier_type": "index",
            "market": market,
            "report_currency": report_currency,
            "data_cutoff": date.today().isoformat(),
            "generated_at": date.today().isoformat(),
        },
        "instrument": {"type": "equity_index", "leveraged": False, "inverse": False},
        "index_profile": {"code": code},
        "market": {},
        "index_methodology": {"methodology_transparent": False},
        "holdings": {"items": [], "count": None, "top10_weight": None, "coverage": 0.0},
        "exposures": {"sectors": {}, "countries": {}, "currencies": {}},
        "industry_analysis": {
            "growth_runway": None,
            "penetration": None,
            "competitive_landscape": None,
            "supply_chain_position": None,
            "bargaining_power": None,
            "cyclicality": None,
        },
        "valuation": {"lookthrough": {}, "scenarios": {}, "fair_value_low": None, "fair_value_high": None},
        "growth_quality": {"earnings_growth": None, "revenue_growth": None, "roe": None, "roic": None},
        "income": {"dividend_yield": None, "dividend_growth_5y": None, "tax_basis": "pre-tax"},
        "risk": {},
        "related_etfs": [],
        "etf_recommendation": {"preferred_code": None, "candidates": [], "reason": "尚未验证对应ETF"},
        "score": {},
        "action": {},
        "confidence": {"valuation": "low", "overall": "low"},
        "hard_gates": {
            "out_of_scope": False,
            "missing_primary_source": True,
            "opaque_methodology": True,
            "insufficient_coverage": True,
            "structural_defect": False,
        },
        "sources": [],
        "audit": {"warnings": [], "field_conflicts": []},
        "where_i_might_be_wrong": [],
    }


def score_index(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    look = snapshot.get("valuation", {}).get("lookthrough", {})
    base = snapshot.get("valuation", {}).get("scenarios", {}).get("base", {})
    methodology = snapshot.get("index_methodology", {})
    holdings = snapshot.get("holdings", {})
    income = snapshot.get("income", {})
    manual = snapshot.get("manual_scores", {})

    dimensions = {
        "valuation_expected_return": _average(
            [
                _linear(base.get("expected_return_annualized"), 0.0, 0.15),
                _linear(base.get("safety_margin"), 0.0, 0.35),
                _linear(look.get("fcf_yield"), 0.0, 0.08),
            ]
        ),
        "underlying_quality_growth": _average(
            [
                _linear(look.get("earnings_growth"), -0.05, 0.15),
                _linear(look.get("revenue_growth"), -0.05, 0.15),
                _linear(look.get("roe"), 0.05, 0.25),
                _linear(look.get("roic"), 0.03, 0.20),
            ]
        ),
        "methodology_diversification": _average(
            [
                100.0 if methodology.get("methodology_transparent") else 0.0,
                _linear(holdings.get("count"), 10, 200),
                _linear(holdings.get("top10_weight"), 0.85, 0.25),
                _linear(methodology.get("annual_turnover"), 0.80, 0.10),
                _linear(methodology.get("single_constituent_cap"), 0.25, 0.08),
            ]
        ),
        "dividend_sustainability": _average(
            [
                _linear(look.get("dividend_yield") or income.get("dividend_yield"), 0.0, 0.05),
                _linear(income.get("dividend_growth_5y"), -0.05, 0.10),
            ]
        ),
        "transparency_structural_risk": _average(
            [
                100.0 if index_primary_evidence_complete(snapshot) else 0.0,
                100.0 if methodology.get("selection_rules") else 0.0,
                100.0 if methodology.get("rebalance_frequency") else 0.0,
                0.0 if snapshot.get("hard_gates", {}).get("structural_defect") else 100.0,
            ]
        ),
    }
    for key, value in manual.items():
        if key in dimensions and number(value) is not None:
            dimensions[key] = clamp(float(value))
    total = sum(dimensions[key] * weight / 100 for key, weight in INDEX_SCORE_WEIGHTS.items())
    return {
        "weights": INDEX_SCORE_WEIGHTS,
        "dimensions": {key: round(value, 2) for key, value in dimensions.items()},
        "total": round(total, 2),
    }


def score_etf_candidate(candidate: Mapping[str, Any]) -> dict[str, Any]:
    product = candidate.get("product", {})
    implementation = candidate.get("implementation", {})
    dimensions = {
        "cost": _average([_linear(product.get("expense_ratio"), 0.015, 0.001)]),
        "tracking": _average(
            [
                _linear(implementation.get("tracking_error"), 0.05, 0.002),
                _linear(implementation.get("tracking_difference"), -0.05, -0.001),
            ]
        ),
        "liquidity": _average(
            [
                _linear(implementation.get("bid_ask_spread"), 0.02, 0.001),
                _linear(implementation.get("average_turnover"), 1_000_000, 100_000_000),
            ]
        ),
        "scale": _average([_linear(product.get("aum"), 50_000_000, 5_000_000_000)]),
        "structure_transparency": _average(
            [
                100.0 if candidate_primary_evidence_complete(candidate) else 0.0,
                100.0 if product.get("replication_method") else 0.0,
            ]
        ),
    }
    total = sum(dimensions[key] * weight / 100 for key, weight in ETF_IMPLEMENTATION_WEIGHTS.items())
    observed = sum(
        number(value) is not None
        for value in (
            product.get("expense_ratio"),
            product.get("aum"),
            implementation.get("tracking_error"),
            implementation.get("bid_ask_spread"),
            implementation.get("average_turnover"),
        )
    )
    confidence = "high" if observed >= 4 else "medium" if observed >= 2 else "low"
    return {
        "weights": ETF_IMPLEMENTATION_WEIGHTS,
        "dimensions": {key: round(value, 2) for key, value in dimensions.items()},
        "total": round(total, 2),
        "confidence": confidence,
    }


def rank_related_etfs(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    index_code = str(snapshot.get("index_profile", {}).get("code") or snapshot.get("metadata", {}).get("ticker") or "")
    index_name = " ".join(str(snapshot.get("index_profile", {}).get("name") or "").casefold().split())
    ranked: list[dict[str, Any]] = []
    for raw in snapshot.get("related_etfs", []) or []:
        candidate = dict(raw)
        candidate["score"] = score_etf_candidate(candidate)
        instrument = candidate.get("instrument", {})
        implementation = candidate.get("implementation", {})
        tracking_error = number(implementation.get("tracking_error"))
        candidate_name = " ".join(str(candidate.get("benchmark_name") or "").casefold().split())
        exact_identity = bool(
            str(candidate.get("benchmark_code") or "") == index_code
            or (
                candidate.get("benchmark_name_verified") is True
                and index_name
                and candidate_name == index_name
            )
        )
        eligible = bool(
            candidate.get("exact_benchmark") is True
            and exact_identity
            and candidate.get("listed") is True
            and instrument.get("type") == "equity_etf"
            and not instrument.get("leveraged")
            and not instrument.get("inverse")
            and candidate_primary_evidence_complete(candidate)
            and number(candidate.get("product", {}).get("expense_ratio")) is not None
            and not (tracking_error is not None and tracking_error > 0.05)
        )
        candidate["eligible"] = eligible
        candidate["status"] = "合格候选" if eligible else "不进入推荐排名"
        ranked.append(candidate)
    ranked.sort(key=lambda item: (bool(item.get("eligible")), number(item.get("score", {}).get("total")) or 0.0), reverse=True)
    eligible = [
        item for item in ranked
        if item.get("eligible") and item.get("score", {}).get("confidence") in {"medium", "high"}
    ]
    preferred = eligible[0] if eligible else None
    return {
        "preferred_code": preferred.get("code") if preferred else None,
        "preferred_name": preferred.get("name") if preferred else None,
        "preferred": preferred,
        "candidates": ranked,
        "reason": (
            "在精确跟踪、产品范围及一手证据硬门槛通过后，按成本、跟踪、流动性、规模和结构透明度排序。"
            if preferred
            else "没有同时满足精确跟踪、非杠杆、已上市和一手产品证据的ETF。"
        ),
    }


def derive_index_action(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    gates = snapshot.get("hard_gates", {})
    confidence = snapshot.get("confidence", {}).get("valuation", "low")
    base = snapshot.get("valuation", {}).get("scenarios", {}).get("base", {})
    expected = number(base.get("expected_return_annualized"))
    margin = number(base.get("safety_margin"))
    preferred = snapshot.get("etf_recommendation", {}).get("preferred") or {}
    preferred_price = number(preferred.get("market", {}).get("price"))
    current_multiple = number(base.get("current_multiple"))
    target_multiple = number(base.get("target_multiple"))
    ratio = target_multiple / current_multiple if current_multiple and target_multiple else None
    fair_etf_price = preferred_price * ratio if preferred_price is not None and ratio else None
    can_price = bool(
        fair_etf_price is not None
        and confidence in {"medium", "high"}
        and index_primary_evidence_complete(snapshot)
        and preferred
    )

    def result(rating: str, label: str, position: str, reason: str) -> dict[str, Any]:
        fx = number(preferred.get("market", {}).get("fx_to_cny"))
        return {
            "rating": rating,
            "label": label,
            "position_range": position,
            "reason": reason,
            "implementation_etf": preferred.get("code"),
            "price_band": {
                "trial_max_local": fair_etf_price * 0.80 if can_price else None,
                "accumulate_max_local": fair_etf_price * 0.70 if can_price else None,
                "fair_value_local": fair_etf_price if can_price else None,
                "trial_max_cny": fair_etf_price * 0.80 * fx if can_price and fx else None,
                "accumulate_max_cny": fair_etf_price * 0.70 * fx if can_price and fx else None,
                "fair_value_cny": fair_etf_price * fx if can_price and fx else None,
            },
        }

    if gates.get("structural_defect") or gates.get("opaque_methodology"):
        return result("avoid", "回避", "0%", "指数规则不透明或存在结构性缺陷")
    if gates.get("missing_primary_source") or confidence == "low":
        return result("watch", "观察", "0%", "指数一手证据或穿透估值覆盖不足")
    if not preferred:
        return result("watch", "观察", "0%", "尚无通过产品硬门槛的对应ETF")
    if expected is None or margin is None:
        return result("watch", "观察", "0%", "无法可靠计算可投资回报或安全边际")
    if expected < 0.05:
        return result("trim", "不新建仓/考虑减持", "0%–3%", "五年预期年化回报低于5%")
    if expected < 0.10 or margin < 0.20:
        return result("watch", "观察", "0%", "未同时达到10%回报和20%安全边际")
    if margin <= 0.30:
        return result("trial", "试探建仓", "1%–3%", "达到建仓门槛但安全边际未超过30%")
    return result("accumulate", "逐步加仓", "3%–8%", "达到10%回报与30%以上安全边际")
