#!/usr/bin/env python3
"""Command-line entry point for ETF research, comparison, update, and validation."""

from __future__ import annotations

import argparse
import copy
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from etf_core import (
    EXCESSIVE_PREMIUM_THRESHOLD,
    SCHEMA_VERSION,
    SCORE_WEIGHTS,
    ScenarioInput,
    base_snapshot,
    comparable,
    compute_lookthrough,
    coverage_confidence,
    deep_merge,
    derive_action,
    diff_snapshots,
    number,
    scenario_return,
    score_snapshot,
)
from index_core import (
    INDEX_SCHEMA_VERSION,
    INDEX_SCORE_WEIGHTS,
    base_index_snapshot,
    candidate_primary_evidence_complete,
    derive_index_action,
    diff_index_snapshots,
    index_primary_evidence_complete,
    rank_related_etfs,
    score_index,
)
from providers import collect_akshare, collect_yfinance, detect_market
from source_policy import (
    FUND_EVIDENCE_ROLES,
    INDEX_EVIDENCE_ROLES,
    auditable_source,
    primary_verification_problem,
    verified_primary_source,
)


SKILL_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT_ROOT = SKILL_ROOT.parents[2]
TEMPLATE_PATH = SKILL_ROOT / "assets" / "report-template.md"
INDEX_TEMPLATE_PATH = SKILL_ROOT / "assets" / "index-report-template.md"

CRITICAL_NUMERIC_PATHS = {
    "market.price": ("market", "price"),
    "market.nav": ("market", "nav"),
    "product.aum": ("product", "aum"),
    "product.expense_ratio": ("product", "expense_ratio"),
    "holdings.coverage": ("holdings", "coverage"),
    "holdings.top10_weight": ("holdings", "top10_weight"),
    "income.distribution_yield": ("income", "distribution_yield"),
    "implementation.premium_discount": ("implementation", "premium_discount"),
}


def load_json(path: str | Path | None) -> dict[str, Any]:
    if not path:
        return {}
    with Path(path).open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"JSON root must be an object: {path}")
    return value


def _nested_value(value: Mapping[str, Any], path: Sequence[str]) -> Any:
    current: Any = value
    for key in path:
        if not isinstance(current, Mapping) or key not in current:
            return None
        current = current[key]
    return current


def _source_label(sources: Sequence[Mapping[str, Any]], fallback: str) -> str:
    return str(sources[0].get("name")) if sources else fallback


def _automatic_conflicts(
    snapshot: Mapping[str, Any], overlay: Mapping[str, Any], overlay_audit: Mapping[str, Any]
) -> list[dict[str, Any]]:
    existing_sources = list(snapshot.get("sources", []))
    overlay_sources = list(overlay.get("sources", []))
    if not existing_sources or not overlay_sources:
        return []
    supplied = {
        str(item.get("field")): item
        for item in overlay_audit.get("field_conflicts", []) or []
        if isinstance(item, Mapping)
    }
    conflicts: list[dict[str, Any]] = []
    for field, path in CRITICAL_NUMERIC_PATHS.items():
        before = number(_nested_value(snapshot, path))
        after = number(_nested_value(overlay, path))
        if before is None or after is None:
            continue
        difference = abs(after - before) / max(abs(before), 1e-12)
        if difference <= 0.01:
            continue
        provided = supplied.get(field) or supplied.get(path[-1]) or {}
        conflicts.append(
            {
                "field": field,
                # Field-level provenance is not always available from aggregators;
                # avoid falsely assigning the retained value to the last source.
                "source_a": {"name": "existing merged snapshot", "value": before},
                "source_b": {"name": _source_label(overlay_sources, "overlay source"), "value": after},
                "difference_ratio": difference,
                "explanation": provided.get("explanation"),
                "retained": "overlay",
            }
        )
    return conflicts


def merge_overlay(snapshot: dict[str, Any], overlay: Mapping[str, Any]) -> dict[str, Any]:
    existing_sources = list(snapshot.get("sources", []))
    existing_warnings = list(snapshot.get("audit", {}).get("warnings", []))
    existing_conflicts = list(snapshot.get("audit", {}).get("field_conflicts", []))
    overlay_copy = copy.deepcopy(dict(overlay))
    auto_conflicts = _automatic_conflicts(snapshot, overlay_copy, overlay_copy.get("audit", {}) or {})
    sources = overlay_copy.pop("sources", []) or []
    audit = overlay_copy.pop("audit", {}) or {}
    deep_merge(snapshot, overlay_copy)
    snapshot["sources"] = existing_sources + [source for source in sources if source not in existing_sources]
    snapshot.setdefault("audit", {})["warnings"] = existing_warnings + list(audit.get("warnings", []))
    auto_fields = {str(item.get("field")) for item in auto_conflicts}
    auto_fields.update(field.rsplit(".", 1)[-1] for field in list(auto_fields))
    explicit = [
        item
        for item in list(audit.get("field_conflicts", []))
        if str(item.get("field")) not in auto_fields
        and item.get("difference_ratio") is not None
        and isinstance(item.get("source_a"), Mapping)
        and isinstance(item.get("source_b"), Mapping)
    ]
    snapshot["audit"]["field_conflicts"] = existing_conflicts + auto_conflicts + explicit
    return snapshot


def _source_is_auditable(source: Mapping[str, Any]) -> bool:
    return auditable_source(source)


def _primary_evidence_complete(snapshot: Mapping[str, Any]) -> bool:
    fund_sources = [
        source
        for source in snapshot.get("sources", [])
        if isinstance(source, Mapping)
        and verified_primary_source(source, FUND_EVIDENCE_ROLES)
    ]
    index_sources = [
        source
        for source in snapshot.get("sources", [])
        if isinstance(source, Mapping)
        and verified_primary_source(source, INDEX_EVIDENCE_ROLES | FUND_EVIDENCE_ROLES)
    ]
    fund_fields = " ".join(
        str(field).lower()
        for source in fund_sources
        for field in source.get("fields", [])
    )
    index_fields = " ".join(
        str(field).lower()
        for source in index_sources
        for field in source.get("fields", [])
    )
    has_fund_evidence = any(
        token in fund_fields for token in ("product", "holding", "fee", "aum", "fund", "基金", "费率")
    )
    has_index_evidence = any(
        token in index_fields for token in ("methodology", "index", "benchmark", "编制", "标的指数")
    )
    return bool(
        fund_sources
        and index_sources
        and has_fund_evidence
        and has_index_evidence
        and snapshot.get("index_methodology", {}).get("methodology_transparent") is True
    )


def _normalize_official_sources(snapshot: dict[str, Any]) -> None:
    primary_sources = [
        source
        for source in snapshot.get("sources", [])
        if verified_primary_source(source)
    ]
    fields_text = " ".join(
        str(field).lower()
        for source in primary_sources
        for field in source.get("fields", [])
    )
    has_fund_evidence = any(token in fields_text for token in ("product", "holding", "fee", "aum", "fund"))
    has_index_evidence = any(token in fields_text for token in ("methodology", "index", "benchmark"))
    methodology_ok = snapshot.get("index_methodology", {}).get("methodology_transparent") is True
    snapshot.setdefault("hard_gates", {})["missing_primary_source"] = not _primary_evidence_complete(snapshot)
    if not primary_sources:
        snapshot.setdefault("audit", {}).setdefault("warnings", []).append(
            "No primary issuer/index/exchange source was supplied; rating is capped at watch."
        )
    if not methodology_ok:
        snapshot.setdefault("audit", {}).setdefault("warnings", []).append(
            "Index methodology transparency was not verified; rating is capped at watch."
        )
    if primary_sources and not (has_fund_evidence and has_index_evidence):
        snapshot.setdefault("audit", {}).setdefault("warnings", []).append(
            "Primary-source records do not cover both fund/product evidence and index methodology."
        )
    unverified = [
        primary_verification_problem(source)
        for source in snapshot.get("sources", [])
        if isinstance(source, Mapping) and primary_verification_problem(source)
    ]
    if unverified:
        snapshot.setdefault("audit", {}).setdefault("warnings", []).append(
            "Primary labels were not trusted because provenance checks failed: " + "; ".join(unverified)
        )


def _effective_lookthrough(snapshot: dict[str, Any], instrument_label: str = "ETF") -> None:
    holdings = snapshot.get("holdings", {}).get("items") or []
    existing_lookthrough = snapshot.get("valuation", {}).get("lookthrough", {}) or {}
    # Official index factsheets often publish an auditable aggregate valuation
    # while the overlay carries only the top constituents for concentration
    # analysis.  Do not replace that aggregate with a calculation over a
    # display-only, financially incomplete top-holdings table.
    has_official_aggregate = bool(
        number(existing_lookthrough.get("aggregate_pe")) is not None
        and number(existing_lookthrough.get("metric_coverage", {}).get("earnings_yield")) is not None
    )
    lookthrough = (
        dict(existing_lookthrough)
        if has_official_aggregate
        else compute_lookthrough(holdings) if holdings else dict(existing_lookthrough)
    )
    stated_coverage = number(snapshot.get("holdings", {}).get("coverage"))
    if stated_coverage is None:
        raw_weight = sum(number(item.get("weight")) or 0 for item in holdings)
        stated_coverage = raw_weight / 100 if raw_weight > 1.000001 else raw_weight
        snapshot.setdefault("holdings", {})["coverage"] = stated_coverage
    metric_coverage = number(lookthrough.get("metric_coverage", {}).get("earnings_yield"))
    if metric_coverage is None:
        metric_coverage = number(lookthrough.get("valuation_coverage")) or 0.0
    effective = min(1.0, max(0.0, (stated_coverage or 0.0) * metric_coverage))
    lookthrough["valuation_coverage"] = effective
    snapshot.setdefault("valuation", {})["lookthrough"] = lookthrough
    snapshot["growth_quality"] = {
        key: lookthrough.get(key)
        for key in ("earnings_growth", "revenue_growth", "roe", "roic")
    }
    confidence = coverage_confidence(effective)
    snapshot.setdefault("confidence", {})["valuation"] = confidence
    snapshot["confidence"]["overall"] = confidence
    if confidence == "low":
        snapshot.setdefault("audit", {}).setdefault("warnings", []).append(
            f"Look-through valuation covers only {effective:.1%} of {instrument_label} weight; precise buy prices are prohibited."
        )


def _calculate_scenarios(snapshot: dict[str, Any], expense_override: float | None = None) -> None:
    valuation = snapshot.setdefault("valuation", {})
    assumptions = valuation.get("scenario_assumptions") or {}
    look = valuation.get("lookthrough", {})
    current_price = number(snapshot.get("market", {}).get("price"))
    current_multiple = number(look.get("aggregate_pe"))
    expense = number(expense_override)
    if expense is None:
        expense = number(snapshot.get("product", {}).get("expense_ratio"))
    if not assumptions:
        snapshot.setdefault("audit", {}).setdefault("warnings", []).append(
            "Scenario assumptions are missing; no target multiple or expected return was invented."
        )
        return
    if current_price is None or current_multiple is None or expense is None:
        snapshot.setdefault("audit", {}).setdefault("warnings", []).append(
            "Price, aggregate P/E, or expense ratio is missing; scenario valuation cannot be completed."
        )
        return
    scenarios: dict[str, Any] = {}
    for key in ("bear", "base", "bull"):
        raw = assumptions.get(key)
        if not isinstance(raw, Mapping):
            continue
        values = {
            "earnings_growth": number(raw.get("earnings_growth")),
            "target_multiple": number(raw.get("target_multiple")),
            "dividend_yield": number(raw.get("dividend_yield")),
            "tracking_drag": number(raw.get("tracking_drag")),
        }
        if any(value is None for value in values.values()):
            snapshot.setdefault("audit", {}).setdefault("warnings", []).append(
                f"{key} scenario is incomplete and was skipped."
            )
            continue
        scenario = ScenarioInput(
            name=key,
            earnings_growth=values["earnings_growth"],
            target_multiple=values["target_multiple"],
            dividend_yield=values["dividend_yield"],
            expense_ratio=number(raw.get("expense_ratio")) if number(raw.get("expense_ratio")) is not None else expense,
            tracking_drag=values["tracking_drag"],
            years=int(number(raw.get("years")) or 5),
        )
        result = scenario_return(
            current_price=current_price, current_multiple=current_multiple, scenario=scenario
        )
        market_currency = str(snapshot.get("market", {}).get("currency") or "").upper()
        fx_change = number(raw.get("fx_change_annualized"))
        if market_currency == "CNY" and fx_change is None:
            fx_change = 0.0
        result["fx_change_annualized"] = fx_change
        result["expected_return_cny_annualized"] = (
            (1 + result["expected_return_annualized"]) * (1 + fx_change) - 1
            if fx_change is not None
            else None
        )
        scenarios[key] = result
    valuation["scenarios"] = scenarios
    fair_prices = [number(item.get("fair_price_today")) for item in scenarios.values()]
    fair_prices = [item for item in fair_prices if item is not None]
    valuation["fair_value_low"] = min(fair_prices) if fair_prices else None
    valuation["fair_value_high"] = max(fair_prices) if fair_prices else None
    fx_to_cny = number(snapshot.get("market", {}).get("fx_to_cny"))
    valuation["fair_value_low_cny"] = valuation["fair_value_low"] * fx_to_cny if fair_prices and fx_to_cny else None
    valuation["fair_value_high_cny"] = valuation["fair_value_high"] * fx_to_cny if fair_prices and fx_to_cny else None


def _reconcile_cross_source_fields(snapshot: dict[str, Any]) -> None:
    """Reconcile derived fields after Yahoo, AKShare, and official overlays."""
    market = snapshot.get("market") or {}
    implementation = snapshot.setdefault("implementation", {})
    if implementation.get("premium_discount") is None and market.get("premium_discount") is not None:
        implementation["premium_discount"] = market["premium_discount"]

    warnings = snapshot.setdefault("audit", {}).setdefault("warnings", [])
    if market.get("nav") is not None:
        warnings[:] = [
            warning
            for warning in warnings
            if warning
            not in {
                "NAV unavailable from Yahoo; premium/discount left missing.",
                "NAV is unavailable from Yahoo Finance.",
            }
        ]


def build_snapshot(
    ticker: str,
    market_arg: str,
    report_currency: str,
    official_data: str | Path | None,
    lookthrough_limit: int,
) -> dict[str, Any]:
    market = detect_market(ticker, market_arg)
    snapshot = base_snapshot(ticker.upper(), market, report_currency.upper())
    snapshot["metadata"]["generated_at"] = datetime.now(timezone.utc).isoformat()
    snapshot = merge_overlay(snapshot, collect_yfinance(ticker, market, lookthrough_limit))
    if market == "CN":
        snapshot = merge_overlay(snapshot, collect_akshare(ticker))
    if official_data:
        snapshot = merge_overlay(snapshot, load_json(official_data))
    _reconcile_cross_source_fields(snapshot)
    _normalize_official_sources(snapshot)
    instrument = snapshot.get("instrument", {})
    if instrument.get("type") != "equity_etf" or instrument.get("leveraged") or instrument.get("inverse"):
        snapshot.setdefault("hard_gates", {})["out_of_scope"] = True
    _effective_lookthrough(snapshot)
    _calculate_scenarios(snapshot)
    tracking_error = number(snapshot.get("implementation", {}).get("tracking_error"))
    if tracking_error is None:
        tracking_error = number(snapshot.get("risk", {}).get("tracking_error"))
    snapshot.setdefault("hard_gates", {})["severe_tracking_anomaly"] = bool(
        tracking_error is not None and tracking_error > 0.05
    )
    premium = number(snapshot.get("implementation", {}).get("premium_discount"))
    snapshot["hard_gates"]["excessive_premium"] = bool(
        premium is not None and premium > EXCESSIVE_PREMIUM_THRESHOLD
    )
    snapshot["score"] = score_snapshot(snapshot)
    snapshot["action"] = derive_action(snapshot)
    return snapshot


def looks_like_index_identifier(identifier: str) -> bool:
    upper = identifier.strip().upper()
    return bool(
        (upper.isdigit() and len(upper) == 6 and upper.startswith("9"))
        or upper.startswith("^")
        or upper.endswith((".CSI", ".CS", ".INDEX"))
    )


def detect_index_market(code: str, requested: str = "auto") -> str:
    if requested.lower() != "auto":
        return requested.upper()
    upper = code.upper()
    if upper.startswith("^") or upper in {"SPX", "NDX", "DJI"}:
        return "US"
    if upper in {"HSI", "HSTECH", "HSCEI"}:
        return "HK"
    return "CN"


def build_index_snapshot(
    code: str,
    market_arg: str,
    report_currency: str,
    official_data: str | Path | None,
) -> dict[str, Any]:
    if not official_data:
        raise ValueError(
            "index research requires --official-data built from an index-provider methodology/factsheet and verified ETF product sources"
        )
    overlay = load_json(official_data)
    instrument = overlay.get("instrument", {})
    if (
        instrument.get("type") != "equity_index"
        or instrument.get("leveraged")
        or instrument.get("inverse")
    ):
        raise ValueError(
            "official index overlay must explicitly classify instrument.type as non-leveraged equity_index"
        )
    overlay_code = str(overlay.get("index_profile", {}).get("code") or "").upper()
    if overlay_code and overlay_code != code.upper():
        raise ValueError(f"official overlay index code {overlay_code} does not match requested code {code.upper()}")
    market = detect_index_market(code, market_arg)
    snapshot = base_index_snapshot(code.upper(), market, report_currency.upper())
    snapshot["metadata"]["generated_at"] = datetime.now(timezone.utc).isoformat()
    snapshot = merge_overlay(snapshot, overlay)
    snapshot.setdefault("index_profile", {})["code"] = code.upper()
    snapshot.setdefault("hard_gates", {})["missing_primary_source"] = not index_primary_evidence_complete(snapshot)
    snapshot["hard_gates"]["opaque_methodology"] = not bool(
        snapshot.get("index_methodology", {}).get("methodology_transparent")
    )
    _effective_lookthrough(snapshot, "index")
    snapshot["hard_gates"]["insufficient_coverage"] = (
        number(snapshot.get("valuation", {}).get("lookthrough", {}).get("valuation_coverage")) or 0.0
    ) < 0.60
    snapshot["etf_recommendation"] = rank_related_etfs(snapshot)
    preferred = snapshot["etf_recommendation"].get("preferred") or {}
    preferred_premium = number(preferred.get("implementation", {}).get("premium_discount"))
    snapshot["hard_gates"]["excessive_premium"] = bool(
        preferred_premium is not None and preferred_premium > EXCESSIVE_PREMIUM_THRESHOLD
    )
    expense = number(preferred.get("product", {}).get("expense_ratio"))
    _calculate_scenarios(snapshot, expense_override=expense)
    snapshot["score"] = score_index(snapshot)
    snapshot["action"] = derive_index_action(snapshot)
    if not snapshot.get("related_etfs"):
        snapshot.setdefault("audit", {}).setdefault("warnings", []).append(
            "No verified exact-tracking ETF candidates were supplied; implementation recommendation is unavailable."
        )
    return snapshot


def safe_slug(value: str) -> str:
    return "".join(character if character.isalnum() or character in "-_." else "-" for character in value)


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    for index in range(2, 1000):
        candidate = path.with_name(f"{path.stem}-{index}{path.suffix}")
        if not candidate.exists():
            return candidate
    raise RuntimeError(f"could not allocate a unique path for {path}")


def write_json(snapshot: Mapping[str, Any], output_root: Path) -> Path:
    ticker = safe_slug(str(snapshot["metadata"]["ticker"]))
    folder = output_root / "data" / "snapshots" / ticker
    folder.mkdir(parents=True, exist_ok=True)
    path = unique_path(folder / f"{ticker}-{date.today():%Y%m%d}.json")
    path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    return path


def fmt(value: Any, kind: str = "plain") -> str:
    raw = number(value)
    if raw is None:
        return "暂无可靠数据"
    if kind == "pct":
        return f"{raw:.2%}"
    if kind == "money":
        return f"{raw:,.2f}"
    if kind == "score":
        return f"{raw:.1f}"
    return f"{raw:,.2f}"


def _source_lines(snapshot: Mapping[str, Any]) -> str:
    if not snapshot.get("sources"):
        return "- 未记录来源"
    return "\n".join(
        f"- [{source.get('name', '未命名来源')}]({source.get('url', '')})"
        f" — {source.get('tier', 'unknown')}, 取数 {source.get('retrieved_at', '未知')}"
        for source in snapshot["sources"]
    )


def _conflict_lines(snapshot: Mapping[str, Any]) -> str:
    conflicts = snapshot.get("audit", {}).get("field_conflicts", []) or []
    if not conflicts:
        return "- 未记录超过阈值的关键字段冲突。"
    return "\n".join(
        f"- `{item.get('field')}`：差异 {fmt(item.get('difference_ratio'), 'pct')}；"
        f"保留 {item.get('retained', '未记录')}；解释：{item.get('explanation') or '缺失（校验不通过）'}"
        for item in conflicts
    )


def _holdings_rows(snapshot: Mapping[str, Any]) -> str:
    items = snapshot.get("holdings", {}).get("items") or []
    if not items:
        return "| 暂无 | 暂无 | 暂无 |"
    return "\n".join(
        f"| {item.get('ticker') or item.get('code', '')} | {item.get('name', '')} | {fmt(item.get('weight'), 'pct')} |"
        for item in items[:10]
    )


def _score_rows(snapshot: Mapping[str, Any]) -> str:
    labels = {
        "valuation_expected_return": "估值与预期回报",
        "underlying_quality_growth": "底层质量、行业与成长",
        "index_construction_diversification": "指数规则与分散度",
        "cost_tracking_liquidity": "成本、跟踪与流动性",
        "dividend_sustainability": "股息及可持续性",
        "governance_transparency_risk": "治理、透明度与结构风险",
    }
    dimensions = snapshot.get("score", {}).get("dimensions", {})
    return "\n".join(
        f"| {labels[key]} | {weight}% | {fmt(dimensions.get(key), 'score')} |"
        for key, weight in SCORE_WEIGHTS.items()
    )


def _scenario_rows(snapshot: Mapping[str, Any]) -> str:
    scenarios = snapshot.get("valuation", {}).get("scenarios", {})
    if not scenarios:
        return "| 暂无 | 暂无 | 暂无 | 暂无 | 暂无 | 暂无 | 暂无 | 暂无 |"
    labels = {"bear": "悲观", "base": "基准", "bull": "乐观"}
    return "\n".join(
        f"| {labels.get(key, key)} | {fmt(item.get('factor_contributions', {}).get('earnings_growth_annualized'), 'pct')} | "
        f"{fmt(item.get('factor_contributions', {}).get('valuation_change_annualized'), 'pct')} | "
        f"{fmt(item.get('factor_contributions', {}).get('net_dividend_after_costs_annualized'), 'pct')} | "
        f"{fmt(item.get('expected_return_annualized'), 'pct')} | "
        f"{fmt(item.get('expected_return_cny_annualized'), 'pct')} | "
        f"{fmt(item.get('safety_margin'), 'pct')} |"
        for key, item in scenarios.items()
    )


def _update_section(snapshot: Mapping[str, Any]) -> str:
    update = snapshot.get("update")
    if not isinstance(update, Mapping):
        return ""
    changes = update.get("changes") or {}

    percent_fields = {
        "index_turnover",
        "expense_ratio",
        "top10_weight",
        "earnings_growth",
        "dividend_yield",
        "tracking_error",
        "bid_ask_spread",
        "expected_return",
    }

    def change_value(field: str, value: Any) -> str:
        numeric = number(value)
        if numeric is not None:
            if field in percent_fields:
                return fmt(numeric, "pct")
            if field == "score":
                return fmt(numeric, "score")
            return fmt(numeric)
        if value is None:
            return "—"
        if isinstance(value, (list, dict)):
            rendered = json.dumps(value, ensure_ascii=False)
            return rendered if len(rendered) <= 120 else rendered[:117] + "..."
        return str(value)

    rows = "\n".join(
        f"| {field} | {change_value(field, change.get('old'))} | {change_value(field, change.get('new'))} | {change_value(field, change.get('delta'))} |"
        for field, change in changes.items()
    ) or "| 无重大字段变化 | — | — | — |"
    return f"""## 本次更新与论文漂移

- **状态**：{update.get('label', update.get('status', '未知'))}
- **原因**：{update.get('reason', '未记录')}

| 字段 | 旧值 | 新值 | 变化 |
|---|---:|---:|---:|
{rows}
"""


def render_report(snapshot: Mapping[str, Any]) -> str:
    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    meta = snapshot.get("metadata", {})
    product = snapshot.get("product", {})
    market = snapshot.get("market", {})
    holdings = snapshot.get("holdings", {})
    look = snapshot.get("valuation", {}).get("lookthrough", {})
    implementation = snapshot.get("implementation", {})
    risk = snapshot.get("risk", {})
    action = snapshot.get("action", {})
    price_band = action.get("price_band") or {}
    warnings = snapshot.get("audit", {}).get("warnings", [])
    wrong = snapshot.get("where_i_might_be_wrong") or [
        "底层持仓或基本面数据的更新日期可能不一致。",
        "目标估值倍数和成长情景依然是需要反复验证的判断。",
        "跨市场、汇率和税率变化可以改变人民币投资者的实际回报。",
    ]
    replacements = {
        "{{ticker}}": str(meta.get("ticker", "")),
        "{{date}}": str(meta.get("data_cutoff", "")),
        "{{name}}": str(product.get("name") or "暂无可靠数据"),
        "{{price}}": fmt(market.get("price"), "money"),
        "{{currency}}": str(market.get("currency") or ""),
        "{{price_cny}}": fmt(market.get("price_cny"), "money"),
        "{{confidence}}": str(snapshot.get("confidence", {}).get("overall", "low")),
        "{{warnings}}": "\n".join(f"- {item}" for item in warnings) or "- 无",
        "{{update_section}}": _update_section(snapshot),
        "{{issuer}}": str(product.get("issuer") or "暂无可靠数据"),
        "{{benchmark}}": str(product.get("benchmark") or "暂无可靠数据"),
        "{{category}}": str(product.get("category") or "暂无可靠数据"),
        "{{expense_ratio}}": fmt(product.get("expense_ratio"), "pct"),
        "{{aum}}": fmt(product.get("aum"), "money"),
        "{{replication}}": str(product.get("replication_method") or "暂无可靠数据"),
        "{{methodology_transparent}}": "是" if snapshot.get("index_methodology", {}).get("methodology_transparent") else "否/未验证",
        "{{holdings_count}}": fmt(holdings.get("count")),
        "{{top10_weight}}": fmt(holdings.get("top10_weight"), "pct"),
        "{{coverage}}": fmt(look.get("valuation_coverage"), "pct"),
        "{{holdings_rows}}": _holdings_rows(snapshot),
        "{{aggregate_pe}}": fmt(look.get("aggregate_pe")),
        "{{aggregate_pb}}": fmt(look.get("aggregate_pb")),
        "{{fcf_yield}}": fmt(look.get("fcf_yield"), "pct"),
        "{{earnings_growth}}": fmt(look.get("earnings_growth"), "pct"),
        "{{revenue_growth}}": fmt(look.get("revenue_growth"), "pct"),
        "{{roe}}": fmt(look.get("roe"), "pct"),
        "{{roic}}": fmt(look.get("roic"), "pct"),
        "{{dividend_yield}}": fmt(look.get("dividend_yield"), "pct"),
        "{{scenario_rows}}": _scenario_rows(snapshot),
        "{{fair_value_low}}": fmt(snapshot.get("valuation", {}).get("fair_value_low"), "money"),
        "{{fair_value_high}}": fmt(snapshot.get("valuation", {}).get("fair_value_high"), "money"),
        "{{fair_value_low_cny}}": fmt(snapshot.get("valuation", {}).get("fair_value_low_cny"), "money"),
        "{{fair_value_high_cny}}": fmt(snapshot.get("valuation", {}).get("fair_value_high_cny"), "money"),
        "{{spread}}": fmt(implementation.get("bid_ask_spread"), "pct"),
        "{{premium}}": fmt(implementation.get("premium_discount"), "pct"),
        "{{tracking_error}}": fmt(implementation.get("tracking_error") or risk.get("tracking_error"), "pct"),
        "{{volatility}}": fmt(risk.get("annualized_volatility"), "pct"),
        "{{drawdown}}": fmt(risk.get("maximum_drawdown"), "pct"),
        "{{score_rows}}": _score_rows(snapshot),
        "{{total_score}}": fmt(snapshot.get("score", {}).get("total"), "score"),
        "{{action_label}}": str(action.get("label") or "观察"),
        "{{position_range}}": str(action.get("position_range") or "0%"),
        "{{action_reason}}": str(action.get("reason") or "数据不足"),
        "{{trial_max_local}}": fmt(price_band.get("trial_max_local"), "money"),
        "{{accumulate_max_local}}": fmt(price_band.get("accumulate_max_local"), "money"),
        "{{trial_max_cny}}": fmt(price_band.get("trial_max_cny"), "money"),
        "{{accumulate_max_cny}}": fmt(price_band.get("accumulate_max_cny"), "money"),
        "{{wrong_items}}": "\n".join(f"- {item}" for item in wrong),
        "{{sources}}": _source_lines(snapshot),
        "{{conflicts}}": _conflict_lines(snapshot),
    }
    for token, value in replacements.items():
        template = template.replace(token, value)
    return template


def write_report(snapshot: Mapping[str, Any], output_root: Path) -> Path:
    ticker = safe_slug(str(snapshot["metadata"]["ticker"]))
    folder = output_root / "reports" / ticker
    folder.mkdir(parents=True, exist_ok=True)
    path = unique_path(folder / f"{ticker}-ETF研究报告-{date.today():%Y%m%d}.md")
    path.write_text(render_report(snapshot), encoding="utf-8")
    return path


def _index_score_rows(snapshot: Mapping[str, Any]) -> str:
    labels = {
        "valuation_expected_return": "估值与预期回报",
        "underlying_quality_growth": "底层质量、行业与成长",
        "methodology_diversification": "指数规则与分散度",
        "dividend_sustainability": "股息及可持续性",
        "transparency_structural_risk": "透明度与结构风险",
    }
    dimensions = snapshot.get("score", {}).get("dimensions", {})
    return "\n".join(
        f"| {labels[key]} | {weight}% | {fmt(dimensions.get(key), 'score')} |"
        for key, weight in INDEX_SCORE_WEIGHTS.items()
    )


def _candidate_rows(snapshot: Mapping[str, Any]) -> str:
    candidates = snapshot.get("etf_recommendation", {}).get("candidates", []) or []
    if not candidates:
        return "| 暂无合格候选 | — | — | — | — | — | — | — | — |"
    return "\n".join(
        f"| {item.get('code', '')} | {item.get('name', '')} | "
        f"{fmt(item.get('product', {}).get('expense_ratio'), 'pct')} | "
        f"{fmt(item.get('product', {}).get('aum'), 'money')} | "
        f"{fmt(item.get('implementation', {}).get('tracking_error'), 'pct')} | "
        f"{fmt(item.get('implementation', {}).get('bid_ask_spread'), 'pct')} | "
        f"{fmt(item.get('implementation', {}).get('premium_discount'), 'pct')} | "
        f"{fmt(item.get('score', {}).get('total'), 'score')} | {item.get('status', '')} |"
        for item in candidates
    )


def _candidate_source_lines(snapshot: Mapping[str, Any]) -> str:
    lines: list[str] = []
    for candidate in snapshot.get("etf_recommendation", {}).get("candidates", []) or []:
        for source in candidate.get("sources", []) or []:
            lines.append(
                f"- **{candidate.get('code')}** — [{source.get('name', '未命名来源')}]({source.get('url', '')})"
                f"，{source.get('tier', 'unknown')}，取数 {source.get('retrieved_at', '未知')}"
            )
    return "\n".join(lines) or "- 未记录ETF候选产品来源。"


def _exposure_rows(values: Mapping[str, Any]) -> str:
    if not values:
        return "| 暂无可靠数据 | 暂无可靠数据 |"
    ranked = sorted(
        values.items(), key=lambda item: number(item[1]) or 0.0, reverse=True
    )
    return "\n".join(f"| {name} | {fmt(weight, 'pct')} |" for name, weight in ranked)


def render_index_report(snapshot: Mapping[str, Any]) -> str:
    template = INDEX_TEMPLATE_PATH.read_text(encoding="utf-8")
    meta = snapshot.get("metadata", {})
    profile = snapshot.get("index_profile", {})
    methodology = snapshot.get("index_methodology", {})
    holdings = snapshot.get("holdings", {})
    look = snapshot.get("valuation", {}).get("lookthrough", {})
    risk = snapshot.get("risk", {})
    exposures = snapshot.get("exposures", {})
    industry = snapshot.get("industry_analysis", {})
    recommendation = snapshot.get("etf_recommendation", {})
    preferred = recommendation.get("preferred") or {}
    action = snapshot.get("action", {})
    band = action.get("price_band") or {}
    warnings = snapshot.get("audit", {}).get("warnings", [])
    wrong = snapshot.get("where_i_might_be_wrong") or [
        "指数公司披露的聚合估值口径可能与逐一穿透口径不同。",
        "指数规则在未来调样时可能改变行业、风格和估值暴露。",
        "首选ETF的费率、规模、流动性和跟踪质量可能变化。",
    ]
    replacements = {
        "{{code}}": str(profile.get("code") or meta.get("ticker") or ""),
        "{{name}}": str(profile.get("name") or "暂无可靠数据"),
        "{{date}}": str(meta.get("data_cutoff") or ""),
        "{{provider}}": str(profile.get("provider") or "暂无可靠数据"),
        "{{currency}}": str(snapshot.get("market", {}).get("currency") or profile.get("currency") or ""),
        "{{level}}": fmt(snapshot.get("market", {}).get("price"), "money"),
        "{{confidence}}": str(snapshot.get("confidence", {}).get("overall") or "low"),
        "{{warnings}}": "\n".join(f"- {item}" for item in warnings) or "- 无",
        "{{update_section}}": _update_section(snapshot),
        "{{universe}}": str(methodology.get("universe") or "暂无可靠数据"),
        "{{selection_rules}}": str(methodology.get("selection_rules") or "暂无可靠数据"),
        "{{weighting}}": str(methodology.get("weighting") or "暂无可靠数据"),
        "{{rebalance}}": str(methodology.get("rebalance_frequency") or "暂无可靠数据"),
        "{{constituent_cap}}": fmt(methodology.get("single_constituent_cap"), "pct"),
        "{{turnover}}": fmt(methodology.get("annual_turnover"), "pct"),
        "{{holdings_count}}": fmt(holdings.get("count")),
        "{{top10_weight}}": fmt(holdings.get("top10_weight"), "pct"),
        "{{coverage}}": fmt(look.get("valuation_coverage"), "pct"),
        "{{holdings_rows}}": _holdings_rows(snapshot),
        "{{sector_rows}}": _exposure_rows(exposures.get("sectors", {})),
        "{{country_rows}}": _exposure_rows(exposures.get("countries", {})),
        "{{growth_runway}}": str(industry.get("growth_runway") or "暂无可靠数据"),
        "{{penetration}}": str(industry.get("penetration") or "暂无可靠数据"),
        "{{competitive_landscape}}": str(industry.get("competitive_landscape") or "暂无可靠数据"),
        "{{supply_chain_position}}": str(industry.get("supply_chain_position") or "暂无可靠数据"),
        "{{bargaining_power}}": str(industry.get("bargaining_power") or "暂无可靠数据"),
        "{{cyclicality}}": str(industry.get("cyclicality") or "暂无可靠数据"),
        "{{aggregate_pe}}": fmt(look.get("aggregate_pe")),
        "{{aggregate_pb}}": fmt(look.get("aggregate_pb")),
        "{{fcf_yield}}": fmt(look.get("fcf_yield"), "pct"),
        "{{earnings_growth}}": fmt(look.get("earnings_growth"), "pct"),
        "{{revenue_growth}}": fmt(look.get("revenue_growth"), "pct"),
        "{{roe}}": fmt(look.get("roe"), "pct"),
        "{{roic}}": fmt(look.get("roic"), "pct"),
        "{{dividend_yield}}": fmt(look.get("dividend_yield"), "pct"),
        "{{scenario_rows}}": _scenario_rows(snapshot),
        "{{volatility}}": fmt(risk.get("annualized_volatility"), "pct"),
        "{{drawdown}}": fmt(risk.get("maximum_drawdown"), "pct"),
        "{{score_rows}}": _index_score_rows(snapshot),
        "{{total_score}}": fmt(snapshot.get("score", {}).get("total"), "score"),
        "{{candidate_rows}}": _candidate_rows(snapshot),
        "{{preferred_code}}": str(recommendation.get("preferred_code") or "暂无合格推荐"),
        "{{preferred_name}}": str(recommendation.get("preferred_name") or ""),
        "{{recommendation_reason}}": str(recommendation.get("reason") or ""),
        "{{action_label}}": str(action.get("label") or "观察"),
        "{{position_range}}": str(action.get("position_range") or "0%"),
        "{{action_reason}}": str(action.get("reason") or "数据不足"),
        "{{etf_currency}}": str(preferred.get("market", {}).get("currency") or ""),
        "{{trial_max_local}}": fmt(band.get("trial_max_local"), "money"),
        "{{accumulate_max_local}}": fmt(band.get("accumulate_max_local"), "money"),
        "{{trial_max_cny}}": fmt(band.get("trial_max_cny"), "money"),
        "{{accumulate_max_cny}}": fmt(band.get("accumulate_max_cny"), "money"),
        "{{wrong_items}}": "\n".join(f"- {item}" for item in wrong),
        "{{sources}}": _source_lines(snapshot),
        "{{candidate_sources}}": _candidate_source_lines(snapshot),
        "{{conflicts}}": _conflict_lines(snapshot),
    }
    for token, value in replacements.items():
        template = template.replace(token, value)
    return template


def write_index_json(snapshot: Mapping[str, Any], output_root: Path) -> Path:
    code = safe_slug(str(snapshot["metadata"]["ticker"]))
    folder = output_root / "data" / "snapshots" / "indices" / code
    folder.mkdir(parents=True, exist_ok=True)
    path = unique_path(folder / f"{code}-{date.today():%Y%m%d}.json")
    path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    return path


def write_index_report(snapshot: Mapping[str, Any], output_root: Path) -> Path:
    code = safe_slug(str(snapshot["metadata"]["ticker"]))
    folder = output_root / "reports" / "indices" / code
    folder.mkdir(parents=True, exist_ok=True)
    path = unique_path(folder / f"{code}-指数研究报告-{date.today():%Y%m%d}.md")
    path.write_text(render_index_report(snapshot), encoding="utf-8")
    return path


def validate_index_snapshot(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    required = (
        "schema_version", "metadata", "instrument", "index_profile", "market",
        "index_methodology", "holdings", "exposures", "industry_analysis", "valuation", "growth_quality",
        "income", "risk", "related_etfs", "etf_recommendation", "score", "action",
        "confidence", "hard_gates", "sources", "audit",
    )
    for key in required:
        if key not in snapshot:
            errors.append(f"missing top-level field: {key}")
    if snapshot.get("schema_version") != INDEX_SCHEMA_VERSION:
        errors.append(f"index schema_version must be {INDEX_SCHEMA_VERSION}")
    instrument = snapshot.get("instrument", {})
    if instrument.get("type") != "equity_index":
        errors.append("instrument.type must be equity_index")
    if instrument.get("leveraged") or instrument.get("inverse"):
        errors.append("leveraged or inverse indices are out of scope")
    if sum(INDEX_SCORE_WEIGHTS.values()) != 100:
        errors.append("index score weights do not sum to 100")
    for key in ("ticker", "market", "report_currency", "data_cutoff"):
        if not snapshot.get("metadata", {}).get(key):
            errors.append(f"metadata.{key} is required")
    if snapshot.get("metadata", {}).get("identifier_type") != "index":
        errors.append("metadata.identifier_type must be index")
    for key in ("code", "name", "provider"):
        if not snapshot.get("index_profile", {}).get(key):
            errors.append(f"index_profile.{key} is required")
    if not isinstance(snapshot.get("related_etfs"), list):
        errors.append("related_etfs must be an array")
    if not isinstance(snapshot.get("industry_analysis"), Mapping):
        errors.append("industry_analysis must be an object")
    if not isinstance(snapshot.get("etf_recommendation"), Mapping):
        errors.append("etf_recommendation must be an object")
    for index, source in enumerate(snapshot.get("sources", [])):
        if not isinstance(source, Mapping) or not _source_is_auditable(source):
            errors.append(f"sources[{index}] lacks auditable name/url/retrieved_at/fields")
        elif problem := primary_verification_problem(source):
            errors.append(f"sources[{index}] {problem}")
    for candidate_index, candidate in enumerate(snapshot.get("related_etfs", []) or []):
        for source_index, source in enumerate(candidate.get("sources", []) or []):
            if not isinstance(source, Mapping) or not _source_is_auditable(source):
                errors.append(
                    f"related_etfs[{candidate_index}].sources[{source_index}] lacks auditable name/url/retrieved_at/fields"
                )
            elif problem := primary_verification_problem(source):
                errors.append(
                    f"related_etfs[{candidate_index}].sources[{source_index}] {problem}"
                )
    primary = index_primary_evidence_complete(snapshot)
    action = snapshot.get("action", {}).get("rating")
    price_band = snapshot.get("action", {}).get("price_band") or {}
    coverage = number(snapshot.get("valuation", {}).get("lookthrough", {}).get("valuation_coverage")) or 0.0
    if not primary and action not in {"watch", "avoid", None}:
        errors.append("missing index-provider primary evidence cannot produce a buy action")
    if not primary and snapshot.get("hard_gates", {}).get("missing_primary_source") is False:
        errors.append("hard_gates.missing_primary_source is inconsistent with index evidence")
    if not primary and any(number(value) is not None for value in price_band.values()):
        errors.append("missing index-provider evidence cannot expose an ETF price band")
    if coverage < 0.60 and action not in {"watch", "avoid", None}:
        errors.append("index valuation coverage below 60% cannot produce a buy action")
    if coverage < 0.60 and any(number(value) is not None for value in price_band.values()):
        errors.append("index valuation coverage below 60% cannot expose an ETF price band")
    preferred_code = snapshot.get("etf_recommendation", {}).get("preferred_code")
    if preferred_code:
        preferred = snapshot.get("etf_recommendation", {}).get("preferred") or {}
        if not preferred.get("eligible") or not candidate_primary_evidence_complete(preferred):
            errors.append("preferred ETF does not pass exact-benchmark/product evidence gates")
        if str(preferred.get("code") or "") != str(preferred_code):
            errors.append("preferred ETF code is inconsistent")
        candidate_codes = {
            str(item.get("code") or "")
            for item in snapshot.get("etf_recommendation", {}).get("candidates", [])
            if item.get("eligible")
        }
        if str(preferred_code) not in candidate_codes:
            errors.append("preferred ETF is not an eligible ranked candidate")
        if str(snapshot.get("action", {}).get("implementation_etf") or "") != str(preferred_code):
            errors.append("action implementation ETF is inconsistent with preferred ETF")
        preferred_premium = number(preferred.get("implementation", {}).get("premium_discount"))
        excessive_premium = bool(
            preferred_premium is not None and preferred_premium > EXCESSIVE_PREMIUM_THRESHOLD
        )
        if excessive_premium and action not in {"watch", "avoid", None}:
            errors.append("ETF premium above 1% cannot produce an index buy action")
        if excessive_premium and any(number(value) is not None for value in price_band.values()):
            errors.append("ETF premium above 1% cannot expose an index action price band")
        if excessive_premium != bool(snapshot.get("hard_gates", {}).get("excessive_premium")):
            errors.append("hard_gates.excessive_premium is inconsistent with preferred ETF premium")
    elif action in {"trial", "accumulate"}:
        errors.append("a buy action requires a qualified implementation ETF")
    for conflict in snapshot.get("audit", {}).get("field_conflicts", []):
        difference = number(conflict.get("difference_ratio")) or 0.0
        if difference > 0.01 and not conflict.get("explanation"):
            errors.append(f"field conflict above 1% lacks explanation: {conflict.get('field')}")
    if not snapshot.get("related_etfs"):
        warnings.append("index snapshot has no verified ETF candidates")
    warnings.extend(snapshot.get("audit", {}).get("warnings", []))
    return {"valid": not errors, "errors": errors, "warnings": warnings}


def validate_snapshot(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    if snapshot.get("instrument", {}).get("type") == "equity_index":
        return validate_index_snapshot(snapshot)
    errors: list[str] = []
    warnings: list[str] = []
    required = [
        "schema_version",
        "metadata",
        "instrument",
        "market",
        "product",
        "index_methodology",
        "holdings",
        "exposures",
        "valuation",
        "growth_quality",
        "income",
        "implementation",
        "risk",
        "score",
        "action",
        "confidence",
        "hard_gates",
        "sources",
        "audit",
    ]
    for key in required:
        if key not in snapshot:
            errors.append(f"missing top-level field: {key}")
    object_fields = (
        "metadata",
        "instrument",
        "market",
        "product",
        "index_methodology",
        "holdings",
        "exposures",
        "valuation",
        "growth_quality",
        "income",
        "implementation",
        "risk",
        "score",
        "action",
        "confidence",
        "hard_gates",
        "audit",
    )
    for key in object_fields:
        if key in snapshot and not isinstance(snapshot.get(key), Mapping):
            errors.append(f"{key} must be an object")
    if snapshot.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version must be {SCHEMA_VERSION}")
    if sum(SCORE_WEIGHTS.values()) != 100:
        errors.append("score weights do not sum to 100")
    metadata = snapshot.get("metadata", {})
    for key in ("ticker", "market", "report_currency", "data_cutoff"):
        if not metadata.get(key):
            errors.append(f"metadata.{key} is required")
    coverage = number(snapshot.get("valuation", {}).get("lookthrough", {}).get("valuation_coverage")) or 0.0
    action = snapshot.get("action", {}).get("rating")
    if coverage < 0.60 and action not in {"watch", "avoid", None}:
        errors.append("coverage below 60% cannot produce a buy/trim action")
    price_band = snapshot.get("action", {}).get("price_band") or {}
    if coverage < 0.60 and any(number(value) is not None for value in price_band.values()):
        errors.append("coverage below 60% cannot expose precise action prices")
    for index, source in enumerate(snapshot.get("sources", [])):
        if not isinstance(source, Mapping) or not _source_is_auditable(source):
            errors.append(f"sources[{index}] lacks auditable name/url/retrieved_at/fields")
        elif problem := primary_verification_problem(source):
            errors.append(f"sources[{index}] {problem}")
    primary = _primary_evidence_complete(snapshot)
    if not primary and action not in {"watch", "avoid", None}:
        errors.append("missing primary source cannot produce a buy/trim action")
    if not primary and any(number(value) is not None for value in price_band.values()):
        errors.append("missing primary source cannot expose precise action prices")
    if not primary and snapshot.get("hard_gates", {}).get("missing_primary_source") is False:
        errors.append("hard_gates.missing_primary_source is inconsistent with source evidence")
    tracking_error = number(snapshot.get("implementation", {}).get("tracking_error"))
    if tracking_error is None:
        tracking_error = number(snapshot.get("risk", {}).get("tracking_error"))
    severe_tracking = snapshot.get("hard_gates", {}).get("severe_tracking_anomaly") or (
        tracking_error is not None and tracking_error > 0.05
    )
    if severe_tracking and action not in {"watch", "avoid", None}:
        errors.append("severe tracking anomaly cannot produce a buy/trim action")
    premium = number(snapshot.get("implementation", {}).get("premium_discount"))
    excessive_premium = bool(
        premium is not None and premium > EXCESSIVE_PREMIUM_THRESHOLD
    )
    if excessive_premium and action not in {"watch", "avoid", None}:
        errors.append("premium above 1% cannot produce a buy/trim action")
    if excessive_premium and any(number(value) is not None for value in price_band.values()):
        errors.append("premium above 1% cannot expose precise action prices")
    if excessive_premium != bool(snapshot.get("hard_gates", {}).get("excessive_premium")):
        errors.append("hard_gates.excessive_premium is inconsistent with implementation premium")
    instrument = snapshot.get("instrument", {})
    out_of_scope = (
        instrument.get("type") != "equity_etf"
        or bool(instrument.get("leveraged"))
        or bool(instrument.get("inverse"))
    )
    if out_of_scope and action not in {"watch", "avoid", None}:
        errors.append("out-of-scope instrument cannot produce a supported action")
    declared_coverage = number(snapshot.get("holdings", {}).get("coverage"))
    items = snapshot.get("holdings", {}).get("items") or []
    if items and declared_coverage is not None:
        weight_sum = sum(number(item.get("weight")) or 0.0 for item in items)
        if weight_sum > 1.000001:
            weight_sum /= 100.0
        if abs(weight_sum - declared_coverage) > 0.01:
            errors.append("holdings.coverage differs from the sum of item weights by more than 1%")
    for conflict in snapshot.get("audit", {}).get("field_conflicts", []):
        difference = number(conflict.get("difference_ratio")) or 0.0
        source_a_value = number((conflict.get("source_a") or {}).get("value"))
        source_b_value = number((conflict.get("source_b") or {}).get("value"))
        if source_a_value is not None and source_b_value is not None:
            recomputed = abs(source_b_value - source_a_value) / max(abs(source_a_value), 1e-12)
            if abs(recomputed - difference) > 0.0001:
                errors.append(f"field conflict difference_ratio is inconsistent: {conflict.get('field')}")
        if difference > 0.01 and not conflict.get("explanation"):
            errors.append(f"field conflict above 1% lacks explanation: {conflict.get('field')}")
    if not snapshot.get("sources"):
        warnings.append("snapshot has no sources")
    warnings.extend(snapshot.get("audit", {}).get("warnings", []))
    return {"valid": not errors, "errors": errors, "warnings": warnings}


def find_latest_snapshot(output_root: Path, ticker: str) -> Path | None:
    folder = output_root / "data" / "snapshots" / safe_slug(ticker.upper())
    files = sorted(folder.glob("*.json")) if folder.exists() else []
    return max(files, key=lambda path: path.stat().st_mtime) if files else None


def find_latest_index_snapshot(output_root: Path, code: str) -> Path | None:
    folder = output_root / "data" / "snapshots" / "indices" / safe_slug(code.upper())
    files = sorted(folder.glob("*.json")) if folder.exists() else []
    return max(files, key=lambda path: path.stat().st_mtime) if files else None


def run_index(args: argparse.Namespace) -> int:
    snapshot = build_index_snapshot(
        args.code, args.market, args.report_currency, args.official_data
    )
    output_root = Path(args.output_root).resolve()
    verdict = validate_index_snapshot(snapshot)
    if not verdict["valid"]:
        print(json.dumps({"snapshot": None, "report": None, "validation": verdict}, ensure_ascii=False, indent=2))
        return 2
    json_path = write_index_json(snapshot, output_root)
    report_path = write_index_report(snapshot, output_root)
    print(
        json.dumps(
            {
                "snapshot": str(json_path),
                "report": str(report_path),
                "preferred_etf": snapshot.get("etf_recommendation", {}).get("preferred_code"),
                "validation": verdict,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if verdict["valid"] else 2


def run_research(args: argparse.Namespace) -> int:
    official_hint = load_json(args.official_data) if args.official_data else {}
    official_is_index = bool(
        official_hint.get("instrument", {}).get("type") == "equity_index"
        or official_hint.get("metadata", {}).get("identifier_type") == "index"
    )
    if args.instrument == "index" or (
        args.instrument == "auto" and (looks_like_index_identifier(args.ticker) or official_is_index)
    ):
        return run_index(
            argparse.Namespace(
                code=args.ticker,
                market=args.market,
                report_currency=args.report_currency,
                official_data=args.official_data,
                output_root=args.output_root,
            )
        )
    snapshot = build_snapshot(
        args.ticker, args.market, args.report_currency, args.official_data, args.lookthrough_limit
    )
    scope_error = _scope_error(snapshot)
    if scope_error:
        print(json.dumps(scope_error, ensure_ascii=False, indent=2), file=sys.stderr)
        return 3
    output_root = Path(args.output_root).resolve()
    verdict = validate_snapshot(snapshot)
    if not verdict["valid"]:
        print(json.dumps({"snapshot": None, "report": None, "validation": verdict}, ensure_ascii=False, indent=2))
        return 2
    json_path = write_json(snapshot, output_root)
    report_path = write_report(snapshot, output_root)
    print(json.dumps({"snapshot": str(json_path), "report": str(report_path), "validation": verdict}, ensure_ascii=False, indent=2))
    return 0 if verdict["valid"] else 2


def _comparison_report(snapshots: Sequence[Mapping[str, Any]]) -> str:
    is_comparable, reason = comparable(snapshots)
    rows = []
    for snapshot in snapshots:
        base = snapshot.get("valuation", {}).get("scenarios", {}).get("base", {})
        rows.append(
            {
                "ticker": snapshot.get("metadata", {}).get("ticker"),
                "score": number(snapshot.get("score", {}).get("total")),
                "pe": number(snapshot.get("valuation", {}).get("lookthrough", {}).get("aggregate_pe")),
                "return": number(base.get("expected_return_annualized")),
                "margin": number(base.get("safety_margin")),
                "expense": number(snapshot.get("product", {}).get("expense_ratio")),
                "confidence": snapshot.get("confidence", {}).get("overall"),
                "action": snapshot.get("action", {}).get("label"),
            }
        )
    eligible = []
    for row, snapshot in zip(rows, snapshots):
        gates = snapshot.get("hard_gates", {})
        gate_failed = any(
            gates.get(key)
            for key in (
                "out_of_scope",
                "missing_primary_source",
                "structural_defect",
                "severe_tracking_anomaly",
                "thesis_invalidated",
                "excessive_premium",
            )
        )
        gate_failed = gate_failed or not _primary_evidence_complete(snapshot)
        instrument = snapshot.get("instrument", {})
        gate_failed = gate_failed or instrument.get("type") != "equity_etf" or bool(
            instrument.get("leveraged") or instrument.get("inverse")
        )
        tracking_error = number(snapshot.get("implementation", {}).get("tracking_error"))
        if tracking_error is None:
            tracking_error = number(snapshot.get("risk", {}).get("tracking_error"))
        gate_failed = gate_failed or bool(tracking_error is not None and tracking_error > 0.05)
        if row["score"] is not None and snapshot.get("confidence", {}).get("valuation") in {"medium", "high"} and not gate_failed:
            eligible.append(row)
    eligible.sort(key=lambda row: row["score"], reverse=True)
    winner = eligible[0]["ticker"] if is_comparable and eligible else None
    table = "\n".join(
        f"| {row['ticker']} | {fmt(row['score'], 'score')} | {fmt(row['pe'])} | "
        f"{fmt(row['return'], 'pct')} | {fmt(row['margin'], 'pct')} | "
        f"{fmt(row['expense'], 'pct')} | {row['confidence']} | {row['action']} |"
        for row in rows
    )
    use_cases = "\n".join(
        f"- **{snapshot.get('metadata', {}).get('ticker')}**：用于获取“{snapshot.get('product', {}).get('benchmark') or snapshot.get('product', {}).get('category') or '目标未充分披露'}”暴露；上市市场 {snapshot.get('metadata', {}).get('market')}，需单独承担对应市场、汇率与指数规则风险。"
        for snapshot in snapshots
    )
    return f"""# ETF比较报告

- **研究日期**：{date.today().isoformat()}
- **可比性**：{'可比' if is_comparable else '不完全可比'}，{reason}
- **首选**：{winner or '不强行选唯一赢家'}

| ETF | 总分 | 穿透PE | 基准预期回报 | 安全边际 | 费率 | 置信度 | 行动 |
|---|---:|---:|---:|---:|---:|---|---|
{table}

## 各自适用场景

{use_cases}

## 判断规则

- 只有验证为跟踪同一基准代码或同一法律全称时才排出首选；类别相同不够。
- 总分不能绕过一手资料、持仓覆盖率和结构性硬门槛。
- 目标不同时，仅列适用场景，不将差异暴露误解为产品优劣。
"""


def _scope_error(snapshot: Mapping[str, Any]) -> dict[str, Any] | None:
    if not snapshot.get("hard_gates", {}).get("out_of_scope"):
        return None
    instrument = snapshot.get("instrument", {})
    return {
        "error": "超出 ETF Value Research v1 范围",
        "instrument_type": instrument.get("type"),
        "supported": "仅美股、港股、内地上市的非杠杆股票型ETF",
        "excluded": "个股、个人组合、债券/商品/加密ETF、杠杆及反向ETF",
    }


def run_compare(args: argparse.Namespace) -> int:
    snapshots: list[dict[str, Any]] = []
    official_dir = Path(args.official_data_dir).resolve() if args.official_data_dir else None
    output_root = Path(args.output_root).resolve()
    for ticker in args.tickers:
        official = None
        if official_dir:
            candidate = official_dir / f"{safe_slug(ticker.upper())}.json"
            official = candidate if candidate.exists() else None
        snapshot = build_snapshot(ticker, args.market, args.report_currency, official, args.lookthrough_limit)
        scope_error = _scope_error(snapshot)
        if scope_error:
            print(json.dumps(dict(scope_error, ticker=ticker), ensure_ascii=False, indent=2), file=sys.stderr)
            return 3
        snapshots.append(snapshot)
    validations = [validate_snapshot(snapshot) for snapshot in snapshots]
    if not all(item["valid"] for item in validations):
        print(json.dumps({"report": None, "validations": validations}, ensure_ascii=False, indent=2))
        return 2
    for snapshot in snapshots:
        write_json(snapshot, output_root)
    folder = output_root / "reports" / "comparisons"
    folder.mkdir(parents=True, exist_ok=True)
    slug = "-vs-".join(safe_slug(str(item["metadata"]["ticker"])) for item in snapshots)
    path = unique_path(folder / f"{slug}-ETF比较报告-{date.today():%Y%m%d}.md")
    path.write_text(_comparison_report(snapshots), encoding="utf-8")
    print(json.dumps({"report": str(path), "validations": validations}, ensure_ascii=False, indent=2))
    return 0 if all(item["valid"] for item in validations) else 2


def run_update(args: argparse.Namespace) -> int:
    output_root = Path(args.output_root).resolve()
    official_hint = load_json(args.official_data) if args.official_data else {}
    explicit_previous = Path(args.previous).resolve() if args.previous else None
    previous_hint = load_json(explicit_previous) if explicit_previous else {}
    official_is_index = bool(
        official_hint.get("instrument", {}).get("type") == "equity_index"
        or official_hint.get("metadata", {}).get("identifier_type") == "index"
    )
    previous_is_index = bool(
        previous_hint.get("instrument", {}).get("type") == "equity_index"
        or previous_hint.get("metadata", {}).get("identifier_type") == "index"
    )
    is_index = args.instrument == "index" or (
        args.instrument == "auto"
        and (official_is_index or previous_is_index or looks_like_index_identifier(args.ticker))
    )
    previous_path = explicit_previous or (
        find_latest_index_snapshot(output_root, args.ticker)
        if is_index
        else find_latest_snapshot(output_root, args.ticker)
    )
    previous = load_json(previous_path) if previous_path else None
    if is_index:
        snapshot = build_index_snapshot(
            args.ticker, args.market, args.report_currency, args.official_data
        )
        snapshot["update"] = (
            diff_index_snapshots(previous, snapshot)
            if previous
            else {"status": "new", "label": "首次研究", "changes": {}, "reason": "未找到历史指数快照"}
        )
        verdict = validate_index_snapshot(snapshot)
        if not verdict["valid"]:
            print(
                json.dumps(
                    {"previous": str(previous_path) if previous_path else None, "snapshot": None, "report": None, "thesis_drift": snapshot["update"], "validation": verdict},
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 2
        json_path = write_index_json(snapshot, output_root)
        report_path = write_index_report(snapshot, output_root)
        print(
            json.dumps(
                {"previous": str(previous_path) if previous_path else None, "snapshot": str(json_path), "report": str(report_path), "thesis_drift": snapshot["update"], "validation": verdict},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    snapshot = build_snapshot(
        args.ticker, args.market, args.report_currency, args.official_data, args.lookthrough_limit
    )
    scope_error = _scope_error(snapshot)
    if scope_error:
        print(json.dumps(scope_error, ensure_ascii=False, indent=2), file=sys.stderr)
        return 3
    snapshot["update"] = (
        diff_snapshots(previous, snapshot)
        if previous
        else {"status": "new", "label": "首次研究", "changes": {}, "reason": "未找到历史快照"}
    )
    verdict = validate_snapshot(snapshot)
    if not verdict["valid"]:
        print(
            json.dumps(
                {"previous": str(previous_path) if previous_path else None, "snapshot": None, "report": None, "thesis_drift": snapshot["update"], "validation": verdict},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 2
    json_path = write_json(snapshot, output_root)
    report_path = write_report(snapshot, output_root)
    print(
        json.dumps(
            {
                "previous": str(previous_path) if previous_path else None,
                "snapshot": str(json_path),
                "report": str(report_path),
                "thesis_drift": snapshot["update"],
                "validation": verdict,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if verdict["valid"] else 2


def run_validate(args: argparse.Namespace) -> int:
    verdict = validate_snapshot(load_json(args.snapshot))
    print(json.dumps(verdict, ensure_ascii=False, indent=2))
    return 0 if verdict["valid"] else 2


def add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--market", default="auto", choices=["auto", "US", "HK", "CN"])
    parser.add_argument("--report-currency", default="CNY")
    parser.add_argument("--output-root", default=str(DEFAULT_OUTPUT_ROOT))
    parser.add_argument("--lookthrough-limit", type=int, default=10)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ETF and Equity Index Value Research Skill CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    research = subparsers.add_parser("research", help="research one equity ETF or auto-route a verified equity index")
    research.add_argument("--ticker", required=True)
    research.add_argument("--instrument", default="auto", choices=["auto", "etf", "index"])
    research.add_argument("--official-data", help="JSON overlay backed by issuer/index/exchange sources")
    add_common(research)
    research.set_defaults(func=run_research)

    index = subparsers.add_parser("index", help="research one equity index and recommend exact-tracking ETFs")
    index.add_argument("--code", required=True)
    index.add_argument("--official-data", required=True, help="index methodology, constituents/valuation, and verified ETF candidates JSON")
    add_common(index)
    index.set_defaults(func=run_index)

    compare = subparsers.add_parser("compare", help="compare 2-5 equity ETFs")
    compare.add_argument("--tickers", nargs="+", required=True)
    compare.add_argument("--official-data-dir", help="directory containing <TICKER>.json overlays")
    add_common(compare)
    compare.set_defaults(func=run_compare)

    update = subparsers.add_parser("update", help="refresh one ETF or equity index and compare with its prior snapshot")
    update.add_argument("--ticker", required=True)
    update.add_argument("--instrument", default="auto", choices=["auto", "etf", "index"])
    update.add_argument("--official-data")
    update.add_argument("--previous", help="specific prior snapshot; defaults to latest saved snapshot")
    add_common(update)
    update.set_defaults(func=run_update)

    validate = subparsers.add_parser("validate", help="validate a JSON snapshot")
    validate.add_argument("--snapshot", required=True)
    validate.set_defaults(func=run_validate)

    args = parser.parse_args(argv)
    if args.command == "compare" and not 2 <= len(args.tickers) <= 5:
        parser.error("compare requires 2-5 tickers")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = parse_args(argv)
        return int(args.func(args))
    except (ValueError, RuntimeError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
