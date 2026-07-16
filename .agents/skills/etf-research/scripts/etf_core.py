"""Pure analytics for the ETF Value Research skill.

The module deliberately contains no network code so every calculation can be
tested from frozen fixtures before live data is trusted.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable, Mapping, Sequence

from source_policy import verified_primary_source


SCHEMA_VERSION = "1.0"
SCORE_WEIGHTS = {
    "valuation_expected_return": 30,
    "underlying_quality_growth": 25,
    "index_construction_diversification": 15,
    "cost_tracking_liquidity": 15,
    "dividend_sustainability": 10,
    "governance_transparency_risk": 5,
}
EXCESSIVE_PREMIUM_THRESHOLD = 0.01


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def pct(value: Any) -> float | None:
    """Return a decimal percentage, accepting 0.12 or 12 for 12%."""
    result = number(value)
    if result is None:
        return None
    return result / 100.0 if abs(result) > 1.0 else result


def normalize_weights(holdings: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    total = 0.0
    for holding in holdings:
        weight = number(holding.get("weight"))
        if weight is None or weight <= 0:
            continue
        rows.append(dict(holding, weight=weight))
        total += weight
    if not rows or total <= 0:
        return []
    return [dict(row, weight=row["weight"] / total) for row in rows]


def weighted_median(values: Sequence[tuple[float, float]]) -> float | None:
    clean = sorted((v, w) for v, w in values if math.isfinite(v) and w > 0)
    total = sum(w for _, w in clean)
    if not clean or total <= 0:
        return None
    cumulative = 0.0
    for value, weight in clean:
        cumulative += weight
        if cumulative >= total / 2:
            return value
    return clean[-1][0]


def _holding_metric(holding: Mapping[str, Any], metric: str) -> float | None:
    direct = number(holding.get(metric))
    if direct is not None:
        return direct
    price = number(holding.get("price"))
    if price is None or price == 0:
        return None
    aliases = {
        "earnings_yield": "eps",
        "book_to_price": "book_value_per_share",
        "fcf_yield": "fcf_per_share",
        "dividend_yield": "dividend_per_share",
    }
    numerator = number(holding.get(aliases.get(metric, "")))
    return numerator / price if numerator is not None else None


def compute_lookthrough(holdings: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Calculate aggregate ETF fundamentals without averaging P/E ratios.

    Earnings yield includes negative EPS. Missing constituents are excluded from
    the estimate but their missing weight remains visible in metric coverage.
    """
    rows = normalize_weights(holdings)
    metrics = [
        "earnings_yield",
        "book_to_price",
        "fcf_yield",
        "dividend_yield",
        "earnings_growth",
        "revenue_growth",
        "roe",
        "roic",
    ]
    result: dict[str, Any] = {
        "holdings_count": len(rows),
        "metric_coverage": {},
        "method": "weighted-yields-including-negative-earnings",
    }
    for metric in metrics:
        observed: list[tuple[float, float]] = []
        for row in rows:
            value = _holding_metric(row, metric)
            if value is not None:
                observed.append((value, row["weight"]))
        coverage = sum(weight for _, weight in observed)
        result["metric_coverage"][metric] = round(coverage, 6)
        if coverage <= 0:
            result[metric] = None
            continue
        if metric in {"earnings_growth", "revenue_growth", "roe", "roic"}:
            result[metric] = weighted_median(observed)
        else:
            result[metric] = sum(value * weight for value, weight in observed) / coverage

    earnings_yield = result.get("earnings_yield")
    book_to_price = result.get("book_to_price")
    result["aggregate_pe"] = 1 / earnings_yield if earnings_yield and earnings_yield > 0 else None
    result["aggregate_pb"] = 1 / book_to_price if book_to_price and book_to_price > 0 else None
    result["valuation_coverage"] = result["metric_coverage"].get("earnings_yield", 0.0)
    return result


def simple_returns(prices: Sequence[float]) -> list[float]:
    clean = [float(p) for p in prices]
    return [clean[i] / clean[i - 1] - 1 for i in range(1, len(clean)) if clean[i - 1] > 0]


def maximum_drawdown(prices: Sequence[float]) -> float | None:
    if not prices:
        return None
    peak = float(prices[0])
    worst = 0.0
    for raw in prices:
        value = float(raw)
        if value <= 0:
            continue
        peak = max(peak, value)
        worst = min(worst, value / peak - 1)
    return worst


def annualized_tracking_error(
    etf_returns: Sequence[float], benchmark_returns: Sequence[float]
) -> float | None:
    length = min(len(etf_returns), len(benchmark_returns))
    if length < 3:
        return None
    active = [etf_returns[-length + i] - benchmark_returns[-length + i] for i in range(length)]
    mean = sum(active) / length
    variance = sum((item - mean) ** 2 for item in active) / (length - 1)
    return math.sqrt(variance) * math.sqrt(252)


def risk_metrics(
    prices: Sequence[float], benchmark_prices: Sequence[float] | None = None
) -> dict[str, float | None]:
    returns = simple_returns(prices)
    if len(returns) < 3:
        return {
            "annualized_return": None,
            "annualized_volatility": None,
            "sharpe": None,
            "sortino": None,
            "maximum_drawdown": maximum_drawdown(prices),
            "tracking_error": None,
        }
    mean = sum(returns) / len(returns)
    variance = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
    volatility = math.sqrt(variance) * math.sqrt(252)
    annualized_return = (math.prod(1 + r for r in returns) ** (252 / len(returns))) - 1
    downside = [min(r, 0.0) for r in returns]
    downside_dev = math.sqrt(sum(r * r for r in downside) / len(downside)) * math.sqrt(252)
    benchmark_returns = simple_returns(benchmark_prices or [])
    return {
        "annualized_return": annualized_return,
        "annualized_volatility": volatility,
        "sharpe": annualized_return / volatility if volatility > 0 else None,
        "sortino": annualized_return / downside_dev if downside_dev > 0 else None,
        "maximum_drawdown": maximum_drawdown(prices),
        "tracking_error": annualized_tracking_error(returns, benchmark_returns),
    }


@dataclass(frozen=True)
class ScenarioInput:
    name: str
    earnings_growth: float
    target_multiple: float
    dividend_yield: float
    expense_ratio: float
    tracking_drag: float
    years: int = 5


def scenario_return(
    *, current_price: float, current_multiple: float, scenario: ScenarioInput
) -> dict[str, Any]:
    if current_price <= 0 or current_multiple <= 0 or scenario.target_multiple <= 0:
        raise ValueError("price and valuation multiples must be positive")
    carry = 1 + scenario.dividend_yield - scenario.expense_ratio - scenario.tracking_drag
    if 1 + scenario.earnings_growth <= 0 or carry <= 0:
        raise ValueError("growth/carry assumptions produce an invalid compound path")
    valuation_ratio = scenario.target_multiple / current_multiple
    terminal_multiplier = (
        (1 + scenario.earnings_growth) ** scenario.years
        * valuation_ratio
        * carry**scenario.years
    )
    annualized = terminal_multiplier ** (1 / scenario.years) - 1
    fair_price_today = current_price * valuation_ratio
    safety_margin = 1 - current_price / fair_price_today
    valuation_change_annualized = valuation_ratio ** (1 / scenario.years) - 1
    net_carry_annualized = carry - 1
    price_return = ((1 + scenario.earnings_growth) ** scenario.years * valuation_ratio) ** (
        1 / scenario.years
    ) - 1
    return {
        "name": scenario.name,
        "years": scenario.years,
        "earnings_growth": scenario.earnings_growth,
        "current_multiple": current_multiple,
        "target_multiple": scenario.target_multiple,
        "dividend_yield": scenario.dividend_yield,
        "expense_ratio": scenario.expense_ratio,
        "tracking_drag": scenario.tracking_drag,
        "price_return_annualized": price_return,
        "expected_return_annualized": annualized,
        "factor_contributions": {
            "earnings_growth_annualized": scenario.earnings_growth,
            "valuation_change_annualized": valuation_change_annualized,
            "net_dividend_after_costs_annualized": net_carry_annualized,
            "note": "因素按复利相乘，不应将百分比简单相加。",
        },
        "fair_price_today": fair_price_today,
        "safety_margin": safety_margin,
    }


def coverage_confidence(coverage: float | None) -> str:
    value = coverage or 0.0
    if value >= 0.85:
        return "high"
    if value >= 0.60:
        return "medium"
    return "low"


def _linear_score(value: float | None, bad: float, good: float) -> float | None:
    if value is None or good == bad:
        return None
    raw = (value - bad) / (good - bad) * 100
    return clamp(raw)


def _average(values: Iterable[float | None], default: float = 0.0) -> float:
    items = list(values)
    if not items:
        return default
    # Missing evidence is not neutral evidence: a sparse snapshot must not earn
    # a high dimension score from the one metric it happens to contain.
    clean = [
        float(value) if value is not None and math.isfinite(float(value)) else 0.0
        for value in items
    ]
    return sum(clean) / len(clean)


def score_snapshot(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    manual = snapshot.get("manual_scores") or {}
    look = snapshot.get("valuation", {}).get("lookthrough", {})
    scenarios = snapshot.get("valuation", {}).get("scenarios", {})
    base = scenarios.get("base") or {}
    product = snapshot.get("product", {})
    index = snapshot.get("index_methodology", {})
    implementation = snapshot.get("implementation", {})
    holdings = snapshot.get("holdings", {})

    components: dict[str, float] = {}
    components["valuation_expected_return"] = _average(
        [
            _linear_score(number(base.get("expected_return_annualized")), 0.0, 0.15),
            _linear_score(number(base.get("safety_margin")), 0.0, 0.35),
            _linear_score(number(look.get("fcf_yield")), 0.0, 0.08),
        ]
    )
    components["underlying_quality_growth"] = _average(
        [
            _linear_score(number(look.get("earnings_growth")), -0.05, 0.15),
            _linear_score(number(look.get("revenue_growth")), -0.05, 0.12),
            _linear_score(number(look.get("roe")), 0.05, 0.25),
            _linear_score(number(look.get("roic")), 0.04, 0.20),
        ]
    )
    components["index_construction_diversification"] = _average(
        [
            100.0 if index.get("methodology_transparent") else 0.0,
            _linear_score(number(holdings.get("count")), 20, 300),
            _linear_score(number(holdings.get("top10_weight")), 0.75, 0.25),
            _linear_score(number(index.get("annual_turnover")), 0.60, 0.10),
        ]
    )
    components["cost_tracking_liquidity"] = _average(
        [
            _linear_score(number(product.get("expense_ratio")), 0.010, 0.001),
            _linear_score(number(implementation.get("tracking_error")), 0.03, 0.002),
            _linear_score(number(implementation.get("bid_ask_spread")), 0.01, 0.0005),
            _linear_score(number(product.get("aum")), 50_000_000, 5_000_000_000),
        ]
    )
    components["dividend_sustainability"] = _average(
        [
            _linear_score(number(look.get("dividend_yield")), 0.0, 0.05),
            _linear_score(number(snapshot.get("income", {}).get("dividend_growth_5y")), -0.05, 0.10),
            _linear_score(number(snapshot.get("income", {}).get("distribution_coverage")), 0.6, 1.2),
        ]
    )
    primary_count = sum(
        1 for source in snapshot.get("sources", []) if verified_primary_source(source)
    )
    components["governance_transparency_risk"] = _average(
        [
            _linear_score(float(primary_count), 0, 3),
            100.0 if product.get("replication_method") else 0.0,
            100.0 if index.get("methodology_transparent") else 0.0,
            0.0 if snapshot.get("hard_gates", {}).get("structural_defect") else 100.0,
        ]
    )

    for name, value in manual.items():
        if name in components and number(value) is not None:
            components[name] = clamp(float(value))
    weighted = sum(components[name] * weight / 100 for name, weight in SCORE_WEIGHTS.items())
    return {
        "weights": SCORE_WEIGHTS,
        "dimensions": {key: round(value, 2) for key, value in components.items()},
        "total": round(weighted, 2),
    }


def derive_action(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    gates = snapshot.get("hard_gates", {})
    instrument = snapshot.get("instrument", {})
    out_of_scope = bool(
        gates.get("out_of_scope")
        or instrument.get("type") != "equity_etf"
        or instrument.get("leveraged")
        or instrument.get("inverse")
    )
    tracking_error = number(snapshot.get("implementation", {}).get("tracking_error"))
    if tracking_error is None:
        tracking_error = number(snapshot.get("risk", {}).get("tracking_error"))
    severe_tracking = bool(
        gates.get("severe_tracking_anomaly")
        or (tracking_error is not None and tracking_error > 0.05)
    )
    premium = number(snapshot.get("implementation", {}).get("premium_discount"))
    excessive_premium = bool(
        premium is not None and premium > EXCESSIVE_PREMIUM_THRESHOLD
    )
    confidence = snapshot.get("confidence", {}).get("valuation", "low")
    base = snapshot.get("valuation", {}).get("scenarios", {}).get("base") or {}
    expected = number(base.get("expected_return_annualized"))
    margin = number(base.get("safety_margin"))
    price = number(snapshot.get("market", {}).get("price"))
    fair_high = number(snapshot.get("valuation", {}).get("fair_value_high"))
    fair_base = number(base.get("fair_price_today"))
    fx_to_cny = number(snapshot.get("market", {}).get("fx_to_cny"))

    def result(rating: str, label: str, position: str, reason: str) -> dict[str, Any]:
        can_price = (
            fair_base is not None
            and confidence in {"medium", "high"}
            and not gates.get("missing_primary_source")
            and not out_of_scope
            and not gates.get("structural_defect")
            and not severe_tracking
            and not excessive_premium
        )
        price_band = {
            "trial_max_local": fair_base * 0.80 if can_price else None,
            "accumulate_max_local": fair_base * 0.70 if can_price else None,
            "fair_value_local": fair_base if can_price else None,
            "trial_max_cny": fair_base * 0.80 * fx_to_cny if can_price and fx_to_cny else None,
            "accumulate_max_cny": fair_base * 0.70 * fx_to_cny if can_price and fx_to_cny else None,
            "fair_value_cny": fair_base * fx_to_cny if can_price and fx_to_cny else None,
        }
        return {
            "rating": rating,
            "label": label,
            "position_range": position,
            "reason": reason,
            "price_band": price_band,
        }

    if out_of_scope:
        return result("avoid", "超出范围", "0%", "不属于第一版支持的非杠杆股票型ETF")
    if gates.get("structural_defect") or gates.get("thesis_invalidated"):
        return result("avoid", "回避/退出", "0%", "结构性硬门槛未通过")
    if severe_tracking:
        return result("watch", "观察", "0%", "跟踪误差异常，须解释并验证产品执行质量")
    if excessive_premium:
        return result(
            "watch",
            "观察",
            "0%",
            f"当前溢价{premium:.2%}超过1%执行硬门槛，等待溢价收敛",
        )
    if gates.get("missing_primary_source") or confidence == "low":
        return result("watch", "观察", "0%", "一手资料或穿透估值覆盖不足")
    if expected is None or margin is None:
        return result("watch", "观察", "0%", "无法可靠计算预期回报或安全边际")
    if expected <= 0:
        return result("avoid", "回避", "0%", "五年预期回报不为正")
    if expected < 0.05 or (price is not None and fair_high is not None and price > fair_high):
        return result("trim", "不新建仓/持有者考虑减持", "0%–3%", "回报低于5%或价格高于公允价值上沿")
    if expected < 0.10 or margin < 0.20:
        return result("watch", "观察", "0%", "未同时达到10%回报和20%安全边际")
    if margin <= 0.30:
        return result("trial", "试探建仓", "1%–3%", "达到建仓门槛但安全边际未超过30%")
    return result("accumulate", "逐步加仓", "3%–8%", "达到10%回报与30%以上安全边际")


def deep_merge(base: dict[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(base.get(key), dict):
            deep_merge(base[key], value)
        else:
            base[key] = value
    return base


def comparable(snapshots: Sequence[Mapping[str, Any]]) -> tuple[bool, str]:
    if len(snapshots) < 2:
        return False, "至少需要两只ETF"

    codes = {
        str(
            s.get("product", {}).get("benchmark_code")
            or s.get("index_methodology", {}).get("benchmark_code")
            or ""
        ).strip().casefold()
        for s in snapshots
    }
    codes.discard("")
    if len(codes) == 1 and all(
        s.get("product", {}).get("benchmark_code")
        or s.get("index_methodology", {}).get("benchmark_code")
        for s in snapshots
    ):
        return True, "已验证跟踪同一基准代码"

    benchmarks = {
        " ".join(str(s.get("product", {}).get("benchmark") or "").casefold().split())
        for s in snapshots
    }
    benchmarks.discard("")
    if len(benchmarks) == 1 and all(s.get("product", {}).get("benchmark") for s in snapshots):
        return True, "已验证跟踪同一基准全称"
    return False, "未验证为同一指数；类别相同也只能按适用场景比较"


def diff_snapshots(old: Mapping[str, Any], new: Mapping[str, Any]) -> dict[str, Any]:
    paths = {
        "index_weighting": ("index_methodology", "weighting"),
        "index_rebalance_frequency": ("index_methodology", "rebalance_frequency"),
        "index_turnover": ("index_methodology", "annual_turnover"),
        "expense_ratio": ("product", "expense_ratio"),
        "aum": ("product", "aum"),
        "holdings_count": ("holdings", "count"),
        "top10_weight": ("holdings", "top10_weight"),
        "aggregate_pe": ("valuation", "lookthrough", "aggregate_pe"),
        "earnings_growth": ("valuation", "lookthrough", "earnings_growth"),
        "dividend_yield": ("valuation", "lookthrough", "dividend_yield"),
        "tracking_error": ("implementation", "tracking_error"),
        "bid_ask_spread": ("implementation", "bid_ask_spread"),
        "average_volume": ("implementation", "average_volume"),
        "score": ("score", "total"),
        "expected_return": ("valuation", "scenarios", "base", "expected_return_annualized"),
    }

    def get_path(obj: Mapping[str, Any], path: Sequence[str]) -> Any:
        current: Any = obj
        for item in path:
            if not isinstance(current, Mapping):
                return None
            current = current.get(item)
        return current

    changes: dict[str, Any] = {}
    for name, path in paths.items():
        before, after = get_path(old, path), get_path(new, path)
        if before != after:
            before_num, after_num = number(before), number(after)
            changes[name] = {
                "old": before,
                "new": after,
                "delta": after_num - before_num if before_num is not None and after_num is not None else None,
            }

    def holding_signature(snapshot: Mapping[str, Any]) -> list[tuple[str, float | None]]:
        return [
            (str(item.get("ticker") or item.get("name") or ""), number(item.get("weight")))
            for item in snapshot.get("holdings", {}).get("items", [])
        ]

    old_holdings, new_holdings = holding_signature(old), holding_signature(new)
    if old_holdings != new_holdings:
        changes["holdings_composition"] = {
            "old": old_holdings,
            "new": new_holdings,
            "delta": None,
        }

    old_benchmark = old.get("product", {}).get("benchmark")
    new_benchmark = new.get("product", {}).get("benchmark")
    if old_benchmark and new_benchmark and old_benchmark != new_benchmark:
        return {"status": "invalidated", "label": "失效", "changes": changes, "reason": "跟踪基准发生变化"}
    if new.get("hard_gates", {}).get("structural_defect"):
        return {"status": "invalidated", "label": "失效", "changes": changes, "reason": "出现结构性缺陷"}

    score_delta = number(changes.get("score", {}).get("delta")) or 0.0
    return_delta = number(changes.get("expected_return", {}).get("delta")) or 0.0
    expense_delta = number(changes.get("expense_ratio", {}).get("delta")) or 0.0
    tracking_delta = number(changes.get("tracking_error", {}).get("delta")) or 0.0
    rule_changed = any(key in changes for key in ("index_weighting", "index_rebalance_frequency"))
    if score_delta <= -10 or return_delta <= -0.03 or expense_delta >= 0.002 or tracking_delta >= 0.01 or rule_changed:
        status, label = "weakened", "弱化"
    elif score_delta >= 10 or return_delta >= 0.03:
        status, label = "improved", "增强"
    else:
        status, label = "unchanged", "未变"
    return {"status": status, "label": label, "changes": changes, "reason": "关键指标变化判定"}


def base_snapshot(ticker: str, market: str, report_currency: str) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "metadata": {
            "ticker": ticker,
            "market": market,
            "report_currency": report_currency,
            "data_cutoff": date.today().isoformat(),
            "generated_at": date.today().isoformat(),
        },
        "instrument": {"type": "equity_etf", "leveraged": False, "inverse": False},
        "market": {},
        "product": {},
        "index_methodology": {"methodology_transparent": False},
        "holdings": {"items": [], "count": None, "top10_weight": None, "coverage": 0.0},
        "exposures": {"sectors": {}, "countries": {}, "currencies": {}},
        "valuation": {"lookthrough": {}, "scenarios": {}, "fair_value_low": None, "fair_value_high": None},
        "growth_quality": {"earnings_growth": None, "revenue_growth": None, "roe": None, "roic": None},
        "income": {},
        "implementation": {},
        "risk": {},
        "score": {},
        "action": {},
        "confidence": {"valuation": "low", "overall": "low"},
        "hard_gates": {
            "out_of_scope": False,
            "structural_defect": False,
            "severe_tracking_anomaly": False,
            "excessive_premium": False,
            "missing_primary_source": True,
            "thesis_invalidated": False,
        },
        "sources": [],
        "audit": {"warnings": [], "field_conflicts": []},
        "where_i_might_be_wrong": [],
    }
