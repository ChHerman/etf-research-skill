# ETF Research Snapshot JSON v1 / Index v1.1

## 目录

1. 顶层字段
2. 一手数据覆盖文件
3. 持仓字段
4. 冲突记录

## 顶层字段

`schema_version` 固定为 `1.0`。快照必须包含：

```text
metadata, instrument, market, product, index_methodology,
holdings, exposures, valuation, growth_quality, income, implementation, risk,
score, action, confidence, hard_gates, sources, audit
```

`metadata` 必须包含 `ticker`, `market`, `report_currency`, `data_cutoff`。

`growth_quality`固定承载`earnings_growth`, `revenue_growth`, `roe`, `roic`；数值来自持仓穿透结果。`action.price_band`同时保存本币与CNY的试探/加仓上限；低置信度或缺少一手证据时这些字段必须为`null`。

## 一手数据覆盖文件

CLI允许用`--official-data`合并一个JSON对象。最小合格示例：

```json
{
  "product": {
    "benchmark": "S&P 500 Index",
    "expense_ratio": 0.0003,
    "replication_method": "full replication"
  },
  "index_methodology": {
    "methodology_transparent": true,
    "weighting": "float-adjusted market capitalization",
    "rebalance_frequency": "quarterly",
    "annual_turnover": 0.03
  },
  "holdings": {
    "as_of": "2026-07-14",
    "count": 504,
    "coverage": 1.0,
    "items": []
  },
  "valuation": {
    "scenario_assumptions": {
      "bear": {"earnings_growth": 0.02, "target_multiple": 16, "dividend_yield": 0.014, "tracking_drag": 0.001, "fx_change_annualized": -0.02},
      "base": {"earnings_growth": 0.06, "target_multiple": 19, "dividend_yield": 0.014, "tracking_drag": 0.0005, "fx_change_annualized": 0.00},
      "bull": {"earnings_growth": 0.09, "target_multiple": 22, "dividend_yield": 0.014, "tracking_drag": 0.0003, "fx_change_annualized": 0.02}
    }
  },
  "sources": [
    {
      "name": "Issuer factsheet",
      "tier": "primary",
      "url": "https://investor.vanguard.com/investment-products/etfs/profile/voo",
      "retrieved_at": "2026-07-15",
      "fields": ["expense ratio", "AUM", "holdings"]
    }
  ]
}
```

小数百分比均用decimal：`0.10` 表示10%，`0.0003` 表示3bps。不得将只有URL、但并未检查内容的条目标成primary。

`primary`来源还必须使用`scripts/source_policy.py`注册的官方HTTPS域名。未注册域名不会被当成一手证据；先人工核对并扩展注册表，不得为了让验证通过而把聚合站或任意域名加入白名单。

## 持仓字段

每个`holdings.items[]`支持：

```text
ticker, name, weight, price, eps, book_value_per_share,
fcf_per_share, dividend_per_share, earnings_growth,
revenue_growth, roe, roic, source
```

也可直接提供`earnings_yield`, `book_to_price`, `fcf_yield`, `dividend_yield`。直接收益率优先于分子/价格推导。权重可以是0–1或0–100，但同一文件必须统一。

## 冲突记录

```json
{
  "audit": {
    "field_conflicts": [
      {
        "field": "aum",
        "source_a": {"name": "Issuer", "value": 1000000000, "as_of": "2026-07-14"},
        "source_b": {"name": "Aggregator", "value": 980000000, "as_of": "2026-07-14"},
        "difference_ratio": 0.02,
        "explanation": "Aggregator update lag; issuer value retained."
      }
    ]
  }
}
```

差异超过1%时`explanation`必填；否则`validate`必须失败。

## 指数快照 v1.1

指数模式的`schema_version`为`1.1`，必须包含：

```text
metadata, instrument, index_profile, market, index_methodology,
holdings, exposures, industry_analysis, valuation, growth_quality, income, risk,
related_etfs, etf_recommendation, score, action, confidence,
hard_gates, sources, audit
```

官方覆盖文件必须显式提供`instrument.type: equity_index`，并将`leveraged`与`inverse`设为`false`；CLI不会再自动覆盖错误的债券、商品、杠杆或反向指数类型。`related_etfs[]`至少支持：

```text
code, name, listed, exact_benchmark, benchmark_code, instrument,
product, market, implementation, sources
```

其中`product`记录`expense_ratio`, `aum`, `replication_method`；`implementation`记录`tracking_error`, `tracking_difference`, `bid_ask_spread`, `average_turnover`, `premium_discount`。`sources`必须分别证明标的指数与产品费率。只有通过硬门槛的候选才能写入`etf_recommendation.preferred`。正溢价超过`0.01`时，`action.rating`只能是`watch`或`avoid`，且`action.price_band`全部为`null`。

`industry_analysis`记录增长空间、渗透率、竞争格局、供应链位置、议价能力与周期性；宽基指数可改为分析经济结构与行业分散，不能用空泛宏观叙事代替证据。
