"""Pure calculations for equity-index research and ETF implementation ranking."""

from __future__ import annotations

import math
from datetime import date
from typing import Any, Iterable, Mapping, Sequence

from etf_core import clamp, number
from source_policy import (
    FUND_EVIDENCE_ROLES,
    INDEX_EVIDENCE_ROLES,
    auditable_source,
    verified_primary_source,
)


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
EXCESSIVE_PREMIUM_THRESHOLD = 0.01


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
    return auditable_source(source)


def index_primary_evidence_complete(snapshot: Mapping[str, Any]) -> bool:
    primary = [
        source
        for source in snapshot.get("sources", [])
        if isinstance(source, Mapping)
        and verified_primary_source(source, INDEX_EVIDENCE_ROLES)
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
        and verified_primary_source(source, FUND_EVIDENCE_ROLES)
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
            "excessive_premium": False,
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
                _linear(abs(number(implementation.get("premium_discount")) or 0.0), 0.03, 0.0)
                if number(implementation.get("premium_discount")) is not None
                else None,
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
        premium = number(implementation.get("premium_discount"))
        candidate["status"] = (
            "合格候选（当前溢价过高，仅观察）"
            if eligible and premium is not None and premium > EXCESSIVE_PREMIUM_THRESHOLD
            else "合格候选" if eligible else "不进入推荐排名"
        )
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
    preferred_premium = number(preferred.get("implementation", {}).get("premium_discount"))
    excessive_premium = bool(
        preferred_premium is not None and preferred_premium > EXCESSIVE_PREMIUM_THRESHOLD
    )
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
        and not excessive_premium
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
    if excessive_premium:
        return result(
            "watch",
            "观察",
            "0%",
            f"首选ETF当前溢价{preferred_premium:.2%}超过1%执行硬门槛，等待溢价收敛",
        )
    if expected is None or margin is None:
        return result("watch", "观察", "0%", "无法可靠计算可投资回报或安全边际")
    if expected < 0.05:
        return result("trim", "不新建仓/考虑减持", "0%–3%", "五年预期年化回报低于5%")
    if expected < 0.10 or margin < 0.20:
        return result("watch", "观察", "0%", "未同时达到10%回报和20%安全边际")
    if margin <= 0.30:
        return result("trial", "试探建仓", "1%–3%", "达到建仓门槛但安全边际未超过30%")
    return result("accumulate", "逐步加仓", "3%–8%", "达到10%回报与30%以上安全边际")


def diff_index_snapshots(old: Mapping[str, Any], new: Mapping[str, Any]) -> dict[str, Any]:
    """Compare index thesis, preferred implementation ETF, and execution quality."""

    paths = {
        "index_name": ("index_profile", "name"),
        "index_provider": ("index_profile", "provider"),
        "selection_rules": ("index_methodology", "selection_rules"),
        "weighting": ("index_methodology", "weighting"),
        "rebalance_frequency": ("index_methodology", "rebalance_frequency"),
        "single_constituent_cap": ("index_methodology", "single_constituent_cap"),
        "annual_turnover": ("index_methodology", "annual_turnover"),
        "holdings_count": ("holdings", "count"),
        "top10_weight": ("holdings", "top10_weight"),
        "aggregate_pe": ("valuation", "lookthrough", "aggregate_pe"),
        "earnings_growth": ("valuation", "lookthrough", "earnings_growth"),
        "dividend_yield": ("valuation", "lookthrough", "dividend_yield"),
        "score": ("score", "total"),
        "expected_return": ("valuation", "scenarios", "base", "expected_return_annualized"),
        "preferred_etf": ("etf_recommendation", "preferred_code"),
        "preferred_expense_ratio": ("etf_recommendation", "preferred", "product", "expense_ratio"),
        "preferred_tracking_error": ("etf_recommendation", "preferred", "implementation", "tracking_error"),
        "preferred_bid_ask_spread": ("etf_recommendation", "preferred", "implementation", "bid_ask_spread"),
        "preferred_average_turnover": ("etf_recommendation", "preferred", "implementation", "average_turnover"),
        "preferred_premium_discount": ("etf_recommendation", "preferred", "implementation", "premium_discount"),
    }

    def get_path(obj: Mapping[str, Any], path: Sequence[str]) -> Any:
        current: Any = obj
        for key in path:
            if not isinstance(current, Mapping):
                return None
            current = current.get(key)
        return current

    changes: dict[str, Any] = {}
    for name, path in paths.items():
        before, after = get_path(old, path), get_path(new, path)
        if before != after:
            before_num, after_num = number(before), number(after)
            changes[name] = {
                "old": before,
                "new": after,
                "delta": after_num - before_num
                if before_num is not None and after_num is not None
                else None,
            }

    def holding_signature(snapshot: Mapping[str, Any]) -> list[tuple[str, float | None]]:
        return [
            (
                str(item.get("code") or item.get("ticker") or item.get("name") or ""),
                number(item.get("weight")),
            )
            for item in snapshot.get("holdings", {}).get("items", [])
        ]

    old_holdings, new_holdings = holding_signature(old), holding_signature(new)
    if old_holdings != new_holdings:
        changes["holdings_composition"] = {"old": old_holdings, "new": new_holdings, "delta": None}

    old_code = str(old.get("index_profile", {}).get("code") or "")
    new_code = str(new.get("index_profile", {}).get("code") or "")
    if old_code and new_code and old_code != new_code:
        return {"status": "invalidated", "label": "失效", "changes": changes, "reason": "指数代码发生变化"}
    new_gates = new.get("hard_gates", {})
    if new_gates.get("out_of_scope") or new_gates.get("structural_defect"):
        return {"status": "invalidated", "label": "失效", "changes": changes, "reason": "指数范围或结构性硬门槛失效"}

    score_delta = number(changes.get("score", {}).get("delta")) or 0.0
    return_delta = number(changes.get("expected_return", {}).get("delta")) or 0.0
    concentration_delta = number(changes.get("top10_weight", {}).get("delta")) or 0.0
    expense_delta = number(changes.get("preferred_expense_ratio", {}).get("delta")) or 0.0
    tracking_delta = number(changes.get("preferred_tracking_error", {}).get("delta")) or 0.0
    premium_before = number(get_path(old, paths["preferred_premium_discount"]))
    premium_after = number(get_path(new, paths["preferred_premium_discount"]))
    premium_crossed = bool(
        premium_after is not None
        and premium_after > EXCESSIVE_PREMIUM_THRESHOLD
        and (premium_before is None or premium_before <= EXCESSIVE_PREMIUM_THRESHOLD)
    )
    method_changed = any(
        key in changes for key in ("selection_rules", "weighting", "rebalance_frequency")
    )
    preferred_lost = bool(get_path(old, paths["preferred_etf"]) and not get_path(new, paths["preferred_etf"]))
    if (
        score_delta <= -10
        or return_delta <= -0.03
        or concentration_delta >= 0.10
        or expense_delta >= 0.002
        or tracking_delta >= 0.01
        or premium_crossed
        or preferred_lost
        or method_changed
    ):
        status, label = "weakened", "弱化"
    elif score_delta >= 10 or return_delta >= 0.03 or concentration_delta <= -0.10:
        status, label = "improved", "增强"
    else:
        status, label = "unchanged", "未变"
    return {"status": status, "label": label, "changes": changes, "reason": "指数论文与ETF实施关键指标变化判定"}
