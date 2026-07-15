"""Free-data provider adapters for US, Hong Kong, and mainland equity ETFs."""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Any

from etf_core import number, risk_metrics


def detect_market(ticker: str, requested: str = "auto") -> str:
    if requested and requested.lower() != "auto":
        value = requested.upper()
        if value not in {"US", "HK", "CN"}:
            raise ValueError("market must be auto, US, HK, or CN")
        return value
    upper = ticker.upper()
    if upper.endswith(".HK"):
        return "HK"
    if upper.endswith((".SS", ".SH", ".SZ")) or upper.isdigit():
        return "CN"
    return "US"


def yfinance_symbol(ticker: str, market: str) -> str:
    upper = ticker.upper()
    if market == "HK":
        return upper if upper.endswith(".HK") else f"{upper.zfill(4)}.HK"
    if market == "CN":
        if upper.endswith(".SH"):
            return upper[:-3] + ".SS"
        if upper.endswith((".SS", ".SZ")):
            return upper
        return f"{upper}.SS" if upper.startswith(("5", "6")) else f"{upper}.SZ"
    return upper


def _expense_decimal(value: Any) -> float | None:
    raw = number(value)
    if raw is None:
        return None
    # Yahoo commonly reports 0.03 to mean 0.03%, but some feeds return 0.0003.
    return raw / 100.0 if raw >= 0.01 else raw


def _last_close(history: Any) -> float | None:
    try:
        if history is None or history.empty:
            return None
        return number(history["Close"].dropna().iloc[-1])
    except (KeyError, IndexError, AttributeError):
        return None


def _history_prices(history: Any) -> list[float]:
    try:
        return [float(v) for v in history["Close"].dropna().tolist() if number(v) and float(v) > 0]
    except (KeyError, AttributeError):
        return []


def _iso_date(value: Any) -> str | None:
    if isinstance(value, str) and len(value) >= 10 and value[4:5] == "-":
        return value[:10]
    epoch = number(value)
    if epoch is None:
        return None
    try:
        return datetime.fromtimestamp(epoch, tz=timezone.utc).date().isoformat()
    except (OSError, OverflowError, ValueError):
        return None


def _parse_top_holdings(fund_data: Any) -> list[dict[str, Any]]:
    try:
        frame = fund_data.top_holdings
    except Exception:
        return []
    if frame is None or getattr(frame, "empty", True):
        return []
    rows: list[dict[str, Any]] = []
    for symbol, row in frame.iterrows():
        weight = number(row.get("Holding Percent"))
        if weight is None:
            continue
        rows.append(
            {
                "ticker": str(symbol),
                "name": row.get("Name") or str(symbol),
                "weight": weight,
                "source": "yfinance/Morningstar top holdings",
            }
        )
    return rows


def _parse_exposure(value: Any) -> dict[str, float]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return {str(k): float(v) for k, v in value.items() if number(v) is not None}
    try:
        if len(value.columns) == 1:
            column = value.columns[0]
            return {str(idx): float(row[column]) for idx, row in value.iterrows() if number(row[column]) is not None}
    except Exception:
        pass
    return {}


def _safe_fund_exposure(fund_data: Any, attribute: str) -> dict[str, float]:
    if fund_data is None:
        return {}
    try:
        return _parse_exposure(getattr(fund_data, attribute))
    except Exception:
        return {}


def _enrich_holding_metrics(yf: Any, holdings: list[dict[str, Any]], limit: int) -> None:
    for holding in holdings[: max(limit, 0)]:
        symbol = holding.get("ticker")
        if not symbol:
            continue
        try:
            info = yf.Ticker(str(symbol)).info or {}
        except Exception as exc:
            holding["data_error"] = str(exc)
            continue
        price = number(info.get("currentPrice") or info.get("regularMarketPrice") or info.get("previousClose"))
        shares = number(info.get("sharesOutstanding"))
        free_cash_flow = number(info.get("freeCashflow"))
        holding.update(
            {
                "price": price,
                "eps": number(info.get("trailingEps")),
                "book_value_per_share": number(info.get("bookValue")),
                "fcf_per_share": free_cash_flow / shares if free_cash_flow is not None and shares else None,
                "dividend_per_share": number(info.get("dividendRate")),
                # Yahoo fundamental ratios are already decimal values: 1.41 means 141%.
                "earnings_growth": number(info.get("earningsGrowth")),
                "revenue_growth": number(info.get("revenueGrowth")),
                "roe": number(info.get("returnOnEquity")),
                "roic": None,
            }
        )


def _classify_scope(name: str, category: str) -> dict[str, Any]:
    text = f"{name} {category}".lower()
    bond_words = ("bond", "treasury", "fixed income", "credit", "government debt", "债")
    commodity_words = ("commodity", "gold", "silver", "oil", "bitcoin", "crypto", "黄金", "商品")
    leveraged_words = (
        "ultra",
        "leveraged",
        "inverse",
        "short",
        "daily long",
        "daily bull",
        "daily bear",
        "杠杆",
        "反向",
    )
    leveraged_pattern = re.search(r"\b\d+(?:\.\d+)?x\b", text) is not None
    directional_pattern = re.search(r"\b(?:bull|bear)\b", text) is not None
    return {
        "is_bond": any(word in text for word in bond_words),
        "is_commodity_or_crypto": any(word in text for word in commodity_words),
        "is_leveraged_or_inverse": leveraged_pattern or directional_pattern or any(word in text for word in leveraged_words),
    }


def _instrument_scope(quote_type: Any, name: str, category: str) -> dict[str, Any]:
    product_scope = _classify_scope(name, category)
    is_etf = str(quote_type or "").upper() == "ETF"
    excluded_product = (
        product_scope["is_bond"]
        or product_scope["is_commodity_or_crypto"]
        or product_scope["is_leveraged_or_inverse"]
    )
    if not is_etf:
        instrument_type = "individual_stock" if str(quote_type or "").upper() == "EQUITY" else "unsupported_instrument"
    elif excluded_product:
        instrument_type = "out_of_scope_etf"
    else:
        instrument_type = "equity_etf"
    return {
        "type": instrument_type,
        "leveraged": product_scope["is_leveraged_or_inverse"],
        "inverse": any(word in f"{name} {category}".lower() for word in ("inverse", "short", "bear")),
        "out_of_scope": not is_etf or excluded_product,
    }


def _fx_to_cny(yf: Any, currency: str | None) -> float | None:
    if not currency or currency.upper() == "CNY":
        return 1.0
    symbol = {"USD": "USDCNY=X", "HKD": "HKDCNY=X"}.get(currency.upper())
    if not symbol:
        return None
    try:
        return _last_close(yf.Ticker(symbol).history(period="5d", auto_adjust=False))
    except Exception:
        return None


def collect_yfinance(ticker: str, market: str, lookthrough_limit: int = 10) -> dict[str, Any]:
    try:
        import yfinance as yf
    except ImportError as exc:
        raise RuntimeError("yfinance is required; install scripts/requirements.txt") from exc

    symbol = yfinance_symbol(ticker, market)
    etf = yf.Ticker(symbol)
    try:
        info = etf.info or {}
    except Exception as exc:
        raise RuntimeError(f"yfinance failed for {symbol}: {exc}") from exc
    history = etf.history(period="5y", auto_adjust=True)
    price = number(info.get("currentPrice") or info.get("regularMarketPrice")) or _last_close(history)
    nav = number(info.get("navPrice"))
    bid, ask = number(info.get("bid")), number(info.get("ask"))
    midpoint = (bid + ask) / 2 if bid is not None and ask is not None and bid + ask > 0 else None
    spread = (ask - bid) / midpoint if midpoint and ask is not None and bid is not None else None
    premium = (price - nav) / nav if price is not None and nav else None
    name = str(info.get("longName") or info.get("shortName") or symbol)
    category = str(info.get("category") or "")
    scope = _instrument_scope(info.get("quoteType"), name, category)
    try:
        fund_data = etf.funds_data
    except Exception:
        fund_data = None
    holdings = _parse_top_holdings(fund_data)
    _enrich_holding_metrics(yf, holdings, lookthrough_limit)
    sector_exposure = _safe_fund_exposure(fund_data, "sector_weightings")
    currency = info.get("currency")
    prices = _history_prices(history)
    fx_rate = _fx_to_cny(yf, currency)

    return {
        "market": {
            "price": price,
            "currency": currency,
            "price_cny": price * fx_rate if price is not None and fx_rate else None,
            "fx_to_cny": fx_rate,
            "nav": nav,
            "premium_discount": premium,
            "as_of": date.today().isoformat(),
        },
        "product": {
            "name": name,
            "issuer": info.get("fundFamily"),
            "category": category or None,
            "benchmark": info.get("benchmark"),
            "aum": number(info.get("totalAssets")),
            "expense_ratio": _expense_decimal(info.get("netExpenseRatio") or info.get("annualReportExpenseRatio")),
            "inception_date": _iso_date(info.get("fundInceptionDate")),
            "replication_method": None,
        },
        "holdings": {
            "items": holdings,
            # The feed often exposes top holdings only. Do not mislabel that
            # subset length as the ETF's total constituent count.
            "count": number(info.get("holdingsCount")),
            "top10_weight": sum(number(row.get("weight")) or 0 for row in holdings[:10]) or None,
            "coverage": sum(number(row.get("weight")) or 0 for row in holdings),
            "as_of": None,
        },
        "exposures": {"sectors": sector_exposure, "countries": {}, "currencies": {}},
        "income": {"distribution_yield": number(info.get("yield")), "dividend_growth_5y": None},
        "implementation": {
            "bid_ask_spread": spread,
            "average_volume": number(info.get("averageVolume")),
            "premium_discount": premium,
        },
        "risk": risk_metrics(prices),
        "instrument": {
            "type": scope["type"],
            "leveraged": scope["leveraged"],
            "inverse": scope["inverse"],
        },
        "hard_gates": {
            "out_of_scope": scope["out_of_scope"],
        },
        "sources": [
            {
                "name": "Yahoo Finance / yfinance",
                "tier": "aggregator",
                "url": f"https://finance.yahoo.com/quote/{symbol}",
                "retrieved_at": date.today().isoformat(),
                "fields": ["price", "history", "fund metadata", "top holdings"],
            }
        ],
        "audit": {
            "warnings": [
                "Yahoo NAV is normally an end-of-day value, not intraday iNAV."
            ]
            if nav is not None
            else ["NAV is unavailable from Yahoo Finance."],
            "field_conflicts": [],
        },
    }


def collect_akshare(ticker: str) -> dict[str, Any]:
    """Collect a narrow mainland ETF overlay. Failure returns warnings, not guesses."""
    try:
        import akshare as ak
    except ImportError:
        return {"audit": {"warnings": ["AKShare is not installed; CN overlay skipped."]}}
    code = ticker.upper().split(".")[0]
    overlay: dict[str, Any] = {"sources": []}
    warnings: list[str] = []
    try:
        spot = ak.fund_etf_spot_em()
        row = spot.loc[spot["代码"].astype(str) == code]
        if not row.empty:
            item = row.iloc[0]
            # Presence in Eastmoney's dedicated ETF universe is stronger scope
            # evidence than Yahoo's occasional EQUITY misclassification for A-share ETFs.
            overlay["instrument"] = {"type": "equity_etf", "leveraged": False, "inverse": False}
            overlay["hard_gates"] = {"out_of_scope": False}
            overlay["market"] = {
                "price": number(item.get("最新价")),
                "currency": "CNY",
                "price_cny": number(item.get("最新价")),
                "fx_to_cny": 1.0,
                "as_of": date.today().isoformat(),
            }
            overlay["implementation"] = {
                "average_volume": number(item.get("成交量")),
                "turnover": number(item.get("成交额")),
            }
    except Exception as exc:
        warnings.append(f"AKShare spot lookup failed: {exc}")
    try:
        nav_table = ak.fund_etf_fund_daily_em()
        row = nav_table.loc[nav_table["基金代码"].astype(str) == code]
        if not row.empty:
            item = row.iloc[0]
            market = overlay.setdefault("market", {})
            nav_columns = [column for column in nav_table.columns if "单位净值" in str(column)]
            market["nav"] = number(item.get(nav_columns[0])) if nav_columns else None
            discount_raw = str(item.get("折价率", "")).replace("%", "")
            reported_discount = number(discount_raw)
            market["discount_rate_reported"] = reported_discount / 100 if reported_discount is not None else None
            price = number(market.get("price"))
            nav = number(market.get("nav"))
            market["premium_discount"] = (price - nav) / nav if price is not None and nav else None
            overlay.setdefault("implementation", {})["premium_discount"] = market["premium_discount"]
    except Exception as exc:
        warnings.append(f"AKShare NAV lookup failed: {exc}")
    overlay["sources"].append(
        {
            "name": "AKShare / Eastmoney",
            "tier": "aggregator",
            "url": "https://github.com/akfamily/akshare",
            "retrieved_at": date.today().isoformat(),
            "fields": ["CN ETF spot", "NAV/discount when available"],
        }
    )
    overlay["audit"] = {"warnings": warnings}
    return overlay
